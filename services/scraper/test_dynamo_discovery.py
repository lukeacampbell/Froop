"""Offline DynamoDB semantics using Moto, plus SQS handler failure tests."""
import json
import os
import unittest
from unittest.mock import Mock, patch

import boto3
from botocore.exceptions import ClientError
from moto import mock_aws

from dynamo_discovery import DynamoDiscovery, decode, encode
from froop_keys import discovery_checkpoint, jobicy_posting, pending_discovery_item, SOURCE_ID
from froop_keys.testing import create_table
from handler import process, lambda_handler
from jobicy import FeedError, CursorRejected
from test_jobicy import FakeClient, page


class DynamoTests(unittest.TestCase):
    def setUp(self):
        self.mock = mock_aws()
        self.mock.start()
        self.addCleanup(self.mock.stop)
        self.db = boto3.client("dynamodb", region_name="us-east-1")
        self.table = create_table(self.db)
        self.now = 10000
        self.store = self.worker()

    def worker(self):
        return DynamoDiscovery(self.db, self.table, clock=lambda: self.now)

    def item(self, key):
        return decode(self.db.get_item(TableName=self.table, Key=encode(key), ConsistentRead=True).get("Item", {}))

    def pending(self, job_id):
        return self.item(pending_discovery_item(SOURCE_ID, f"jobicy.{job_id}"))

    def test_baseline_new_id_and_repeated_pass(self):
        self.store.run(FakeClient(page()))
        self.assertTrue(self.item(jobicy_posting(1)))
        self.assertEqual(self.pending(1), {})
        self.now += 3600
        self.worker().run(FakeClient(page((1, 2))))
        self.assertNotIn("GSI1PK", self.item(jobicy_posting(1)))
        self.assertEqual(self.pending(2)["postingKey"], "jobicy.2")
        self.now += 3600
        self.worker().run(FakeClient(page((1, 2))))
        self.assertEqual(self.db.scan(TableName=self.table)["Count"], 4)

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
        self.assertTrue(self.item(jobicy_posting(2)))
        self.assertEqual(self.pending(2), {})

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
        self.assertTrue(self.item(jobicy_posting(11)))
        self.assertEqual(self.pending(11), {})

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
        self.assertTrue(self.item(jobicy_posting(2)))
        self.assertEqual(self.pending(2), {})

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

    def test_acknowledged_pending_item_not_recreated_on_replay(self):
        self.store.run(FakeClient(page(())))
        self.now += 3600
        self.worker().run(FakeClient(page()))
        key = pending_discovery_item(SOURCE_ID, "jobicy.1")
        self.assertEqual(self.pending(1), dict(key, itemType="PendingDiscovery",
                                               postingKey="jobicy.1", createdAt=self.now))
        original = self.item(jobicy_posting(1))
        self.db.delete_item(TableName=self.table, Key=encode(key))
        self.now += 3600
        self.worker().run(FakeClient(page()))
        self.assertEqual(self.pending(1), {})
        self.assertEqual(self.item(jobicy_posting(1))["firstSeenAt"], original["firstSeenAt"])

    def test_legacy_pending_marker_survives_replay_without_a_second_work_item(self):
        self.store.run(FakeClient(page(())))
        self.now += 3600
        legacy = dict(jobicy_posting(1), discoveryStatus="pending", firstSeenAt=123,
                      GSI1PK="DISCOVERY#jobicy.engineering#PENDING", GSI1SK="POSTING#jobicy.1")
        self.db.put_item(TableName=self.table, Item=encode(legacy))
        self.worker().run(FakeClient(page()))
        item = self.item(jobicy_posting(1))
        self.assertEqual(item["GSI1PK"], legacy["GSI1PK"])
        self.assertEqual(item["firstSeenAt"], 123)
        self.assertEqual(self.pending(1), {})

    def test_pending_condition_rolls_back_whole_chunk_then_retry_saves_both_pairs(self):
        self.store.run(FakeClient(page(())))
        self.now += 3600
        key = pending_discovery_item(SOURCE_ID, "jobicy.2")
        self.db.put_item(TableName=self.table, Item=encode(dict(key, createdAt=1)))
        with self.assertRaises(ClientError) as error:
            self.worker().run(FakeClient(page((1, 2))))
        self.assertEqual(error.exception.response["Error"]["Code"], "TransactionCanceledException")
        for job_id in (1, 2):
            self.assertEqual(self.item(jobicy_posting(job_id)), {})
        self.assertEqual(self.pending(1), {})
        self.assertEqual(self.pending(2)["createdAt"], 1)
        self.db.delete_item(TableName=self.table, Key=encode(key))
        self.worker().run(FakeClient(page((1, 2))))
        for job_id in (1, 2):
            self.assertEqual(self.pending(job_id)["createdAt"], self.item(jobicy_posting(job_id))["firstSeenAt"])

    def test_lost_transaction_response_replays_without_duplicate_work(self):
        self.store.run(FakeClient(page(())))
        self.now += 3600
        write = self.db.transact_write_items

        def lose_response(**kwargs):
            write(**kwargs)
            raise TimeoutError("response lost")

        jobs = tuple(range(1, 13))
        with patch.object(self.db, "transact_write_items", side_effect=lose_response), self.assertRaises(TimeoutError):
            self.worker().run(FakeClient(page(jobs)))
        committed_at = self.now
        self.assertEqual(self.pending(10)["createdAt"], committed_at)
        self.assertEqual(self.pending(11), {})
        self.now += 1
        self.worker().run(FakeClient(page(jobs)))
        for job_id in jobs:
            expected = committed_at if job_id <= 10 else self.now
            self.assertEqual(self.pending(job_id)["createdAt"], expected)
            self.assertEqual(self.item(jobicy_posting(job_id))["firstSeenAt"], expected)
        self.assertEqual(self.db.scan(TableName=self.table)["Count"], 1 + 2 * len(jobs))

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
        self.assertEqual(self.pending(2)["postingKey"], "jobicy.2")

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
