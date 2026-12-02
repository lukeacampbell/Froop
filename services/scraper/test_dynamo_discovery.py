"""Offline DynamoDB semantics using Moto, plus SQS handler failure tests."""
import json
import os
import unittest
from unittest.mock import Mock, patch

import boto3
from botocore.exceptions import ClientError
from moto import mock_aws

from dynamo_discovery import DynamoDiscovery, decode, encode
from froop_keys import discovery_checkpoint, jobicy_posting, SOURCE_ID
from handler import process, lambda_handler
from jobicy import FeedError, CursorRejected
from test_jobicy import FakeClient, page


class DynamoTests(unittest.TestCase):
    def setUp(self):
        self.mock = mock_aws()
        self.mock.start()
        self.addCleanup(self.mock.stop)
        self.db = boto3.client("dynamodb", region_name="us-east-1")
        self.table = "froop-test"
        self.db.create_table(TableName=self.table, BillingMode="PAY_PER_REQUEST",
            KeySchema=[{"AttributeName": "PK", "KeyType": "HASH"}, {"AttributeName": "SK", "KeyType": "RANGE"}],
            AttributeDefinitions=[{"AttributeName": k, "AttributeType": "S"} for k in ("PK", "SK")])
        self.now = 10000
        self.store = self.worker()

    def worker(self):
        return DynamoDiscovery(self.db, self.table, clock=lambda: self.now)

    def item(self, key):
        return decode(self.db.get_item(TableName=self.table, Key=encode(key), ConsistentRead=True).get("Item", {}))

    def test_baseline_new_id_and_repeated_pass(self):
        self.store.run(FakeClient(page()))
        self.assertEqual(self.item(jobicy_posting(1))["discoveryStatus"], "baseline")
        self.now += 3600
        self.worker().run(FakeClient(page((1, 2))))
        self.assertNotIn("GSI1PK", self.item(jobicy_posting(1)))
        self.assertEqual(self.item(jobicy_posting(2))["discoveryStatus"], "pending")
        self.now += 3600
        self.worker().run(FakeClient(page((1, 2))))
        self.assertEqual(self.db.scan(TableName=self.table)["Count"], 3)

    def test_crash_after_writes_before_checkpoint_replays_quietly(self):
        original = self.store.save_state
        def crash(values):
            if "baselineComplete" in values:
                raise RuntimeError("crash")
            original(values)
        with patch.object(self.store, "save_state", side_effect=crash), self.assertRaises(RuntimeError):
            self.store.run(FakeClient(page()))
        self.assertFalse(self.item(discovery_checkpoint()).get("baselineComplete", False))
        self.worker().run(FakeClient(page((1, 2))))
        self.assertEqual(self.item(jobicy_posting(2))["discoveryStatus"], "baseline")

    def test_partial_chunk_failure_resumes_without_losing_ids(self):
        original = self.db.transact_write_items
        calls = 0
        def fail_second(**kwargs):
            nonlocal calls
            calls += 1
            if calls == 2:
                raise RuntimeError("transient failure")
            return original(**kwargs)
        with patch.object(self.db, "transact_write_items", side_effect=fail_second), self.assertRaises(RuntimeError):
            self.store.run(FakeClient(page(tuple(range(1, 12)))))
        self.assertEqual(self.db.scan(TableName=self.table)["Count"], 11)
        self.worker().run(FakeClient(page(tuple(range(1, 12)))))
        self.assertEqual(self.db.scan(TableName=self.table)["Count"], 12)
        self.assertEqual(self.item(jobicy_posting(11))["discoveryStatus"], "baseline")

    def test_stale_worker_cannot_write_or_release_new_lease(self):
        self.store.claim()
        self.now += 181
        newer = self.worker()
        newer.claim()
        with self.assertRaises(ClientError):
            self.store.persist_page(FakeClient(page()).fetch(None)[0], False)
        with self.assertRaises(ClientError):
            self.store.save_state({"baselineComplete": True})
        self.store.release()
        self.assertEqual(self.item(discovery_checkpoint())["leaseOwner"], newer.owner)
        self.assertEqual(self.item(jobicy_posting(1)), {})

    def test_busy_and_hourly_cooldown_do_not_fetch(self):
        self.store.claim()
        client = FakeClient()
        self.assertEqual(self.worker().run(client)["status"], "busy_or_cooldown")
        self.store.release()
        self.store.run(FakeClient(page()))
        self.assertEqual(self.worker().run(client)["status"], "busy_or_cooldown")
        self.assertEqual(client.calls, [])

    def test_checkpoint_and_cursor_expiry_keep_baseline_quiet(self):
        self.store.run(FakeClient(page(cursor="a")), max_pages=1)
        self.now += 24 * 3600
        client = FakeClient(page((1, 2)))
        self.worker().run(client)
        self.assertEqual(client.calls, [None])
        self.assertEqual(self.item(jobicy_posting(2))["discoveryStatus"], "baseline")

    def test_rejected_cursor_restarts_and_cycle_fails(self):
        self.store.run(FakeClient(page(cursor="a")), max_pages=1)
        with self.assertRaises(FeedError):
            self.worker().run(FakeClient(page((2,), "a")))
        client = FakeClient(CursorRejected(), page((1, 2)))
        self.worker().run(client)
        self.assertEqual(client.calls, ["a", None])

    def test_item_limit_validates_entire_page_before_writes(self):
        jobs, _ = FakeClient(page((1, 2))).fetch(None)
        jobs[1]["description"] = "x" * (300 * 1024)
        feed = Mock()
        feed.fetch.return_value = (jobs, None)
        with self.assertRaises(FeedError):
            self.store.run(feed)
        self.assertEqual(self.item(jobicy_posting(1)), {})

    def test_acknowledged_pending_index_not_recreated_on_replay(self):
        self.store.run(FakeClient(page(())))
        self.now += 3600
        self.worker().run(FakeClient(page()))
        self.db.update_item(TableName=self.table, Key=encode(jobicy_posting(1)),
            UpdateExpression="SET discoveryStatus=:done REMOVE GSI1PK, GSI1SK",
            ExpressionAttributeValues=encode({":done": "complete"}))
        self.now += 3600
        self.worker().run(FakeClient(page()))
        item = self.item(jobicy_posting(1))
        self.assertNotIn("GSI1PK", item)
        self.assertEqual(item["discoveryStatus"], "complete")

    def test_low_time_checkpoints_without_fetch(self):
        client = FakeClient()
        result = self.store.run(client, remaining_ms=lambda: 59000)
        self.assertEqual(result["status"], "checkpointed")
        self.assertEqual(client.calls, [])
        self.assertEqual(self.item(discovery_checkpoint())["leaseUntil"], 0)

    def test_execution_duration_does_not_skip_next_hourly_tick(self):
        self.now = 17 * 60
        feed = Mock()
        def slow_page(cursor):
            self.now += 10
            return FakeClient(page()).fetch(cursor)
        feed.fetch.side_effect = slow_page
        self.store.run(feed)
        self.now = 17 * 60 + 3600
        client = FakeClient(page((1, 2)))
        self.assertEqual(self.worker().run(client)["status"], "complete")
        self.assertEqual(self.item(jobicy_posting(2))["discoveryStatus"], "pending")

    def test_unprocessed_read_does_not_advance_cursor(self):
        with patch.object(self.db, "batch_get_item", return_value={"UnprocessedKeys": {"remaining": {}}}), self.assertRaises(FeedError):
            self.store.run(FakeClient(page()))
        self.assertFalse(self.item(discovery_checkpoint()).get("baselineComplete", False))


class HandlerTests(unittest.TestCase):
    def setUp(self):
        self.record = {"messageId": "message-1", "body": json.dumps({"schemaVersion": 1, "sourceId": SOURCE_ID})}

    def test_continuation_only_after_checkpoint(self):
        store, sqs, context = Mock(), Mock(), Mock()
        store.run.return_value = {"status": "checkpointed"}
        process(self.record, context, store, Mock(), sqs, "queue", 10)
        sqs.send_message.assert_called_once()
        store.run.return_value = {"status": "complete"}
        sqs.reset_mock()
        process(self.record, context, store, Mock(), sqs, "queue", 10)
        sqs.send_message.assert_not_called()

    def test_send_failure_is_not_acknowledged(self):
        store, sqs = Mock(), Mock()
        store.run.return_value = {"status": "checkpointed"}
        sqs.send_message.side_effect = RuntimeError("send failed")
        with self.assertRaises(RuntimeError):
            process(self.record, Mock(), store, Mock(), sqs, "queue", 10)

    @patch.dict(os.environ, {"TABLE_NAME": "table", "SCRAPE_QUEUE_URL": "queue"})
    @patch("handler.boto3.client")
    @patch("handler.process", side_effect=FeedError("private description must not be logged"))
    def test_partial_batch_failure_has_only_safe_logs(self, process_mock, client_mock):
        context = Mock(function_name="froop-test")
        with patch("builtins.print") as log:
            result = lambda_handler({"Records": [self.record]}, context)
        self.assertEqual(result, {"batchItemFailures": [{"itemIdentifier": "message-1"}]})
        self.assertNotIn("private description", str(log.call_args_list))
        self.assertIn("FailedRecords", str(log.call_args_list))

    def test_unsupported_source_never_reaches_store(self):
        store = Mock()
        with self.assertRaises(ValueError):
            process({"body": '{"sourceId":"arbitrary"}'}, Mock(), store, Mock(), Mock(), "queue", 10)
        store.run.assert_not_called()
