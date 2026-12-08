"""Offline DynamoDB semantics using Moto, plus SQS handler failure tests."""
from datetime import datetime, timezone
import json
import os
import unittest
from unittest.mock import Mock, patch

import boto3
from botocore.exceptions import ClientError
from moto import mock_aws

from dynamo_discovery import DynamoDiscovery, RETENTION_SECONDS, decode, encode
from froop_keys import (
    SOURCE_ID,
    discovery_checkpoint,
    jobicy_posting,
    pending_discovery_item,
    recent_postings_gsi1pk,
    source_meta,
)
from froop_keys.testing import create_table
from handler import lambda_handler, process
from jobicy import CursorRejected, FeedError
from test_jobicy import FakeClient, page


def custom_page(rows, cursor=None):
    return json.dumps(dict(jobCount=len(rows), nextCursor=cursor, hasMore=cursor is not None,
        jobs=[dict(id=ident, jobTitle=title, companyName="Example", jobGeo=location,
                   url=f"https://jobicy.com/jobs/{ident}-role", pubDate=pub_date,
                   jobDescription="<p>Build APIs.</p>")
              for ident, title, location, pub_date in rows])).encode()


class DynamoTests(unittest.TestCase):
    def setUp(self):
        self.mock = mock_aws()
        self.mock.start()
        self.addCleanup(self.mock.stop)
        self.db = boto3.client("dynamodb", region_name="us-east-1")
        self.table = create_table(self.db)
        self.now = 1_764_676_800  # 2025-12-02T12:00:00Z
        self.logs = []
        self.store = self.worker()

    def worker(self):
        return DynamoDiscovery(self.db, self.table, clock=lambda: self.now, log=self.logs.append)

    def item(self, key):
        raw_key = {"PK": key["PK"], "SK": key["SK"]}
        return decode(self.db.get_item(TableName=self.table, Key=encode(raw_key), ConsistentRead=True).get("Item", {}))

    def pending(self, job_id):
        return self.item(pending_discovery_item(SOURCE_ID, f"jobicy.{job_id}"))

    def test_jdm_t03_criterion_1_seeding_the_feed_source_is_idempotent(self):
        """The one catalog source (JDM-I01 amendment A) is seeded by the worker, once."""
        for _ in range(3):
            self.worker().ensure_source_meta()
            self.store.ensure_source_meta()
        meta = self.item(source_meta(SOURCE_ID))
        self.assertEqual((meta["itemType"], meta["visibility"], meta["provider"], meta["enabled"]),
                         ("Source", "catalog", "jobicy", True))
        sources = self.db.scan(TableName=self.table, FilterExpression="itemType = :s",
                               ExpressionAttributeValues={":s": {"S": "Source"}})["Items"]
        self.assertEqual(len(sources), 1)
        # A reseed after the worker recorded health or an operator changed config overwrites nothing.
        self.db.update_item(TableName=self.table, Key=encode({"PK": meta["PK"], "SK": meta["SK"]}),
                            UpdateExpression="SET displayName = :n, lastErrorCode = :e",
                            ExpressionAttributeValues=encode({":n": "Renamed", ":e": "FeedError"}))
        self.worker().ensure_source_meta()
        again = self.item(source_meta(SOURCE_ID))
        self.assertEqual((again["displayName"], again["lastErrorCode"]), ("Renamed", "FeedError"))

    def test_baseline_new_id_and_repeated_pass(self):
        self.store.run(FakeClient(page()))
        first = self.item(jobicy_posting(1))
        self.assertEqual(first["GSI1PK"], recent_postings_gsi1pk(SOURCE_ID))
        self.assertEqual(first["GSI1SK"], "2026-11-27T12:00:00Z#jobicy.1")
        self.assertEqual(first["expiresAt"], 1_764_676_800 + RETENTION_SECONDS)
        self.assertEqual(self.pending(1), {})
        self.now += 3600
        self.worker().run(FakeClient(page((1, 2))))
        second = self.item(jobicy_posting(2))
        self.assertEqual(second["GSI1SK"], "2026-11-27T12:00:00Z#jobicy.2")
        self.assertEqual(self.pending(2)["postingKey"], "jobicy.2")
        self.assertNotIn("expiresAt", self.pending(2))
        self.now += 3600
        self.worker().run(FakeClient(page((1, 2))))
        self.assertEqual(self.db.scan(TableName=self.table)["Count"], 5)
        meta = self.item(source_meta(SOURCE_ID))
        self.assertEqual(meta["provider"], "jobicy")
        self.assertEqual(meta["visibility"], "catalog")
        self.assertEqual(meta["displayName"], "Jobicy engineering")
        self.assertTrue(meta["enabled"])
        self.assertEqual(meta["lastSuccessAt"], self.now)
        self.assertNotIn("lastErrorCode", meta)
        self.assertNotIn("expiresAt", meta)
        self.assertNotIn("expiresAt", self.item(discovery_checkpoint()))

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
        self.assertEqual(self.db.scan(TableName=self.table)["Count"], 12)
        self.worker().run(FakeClient(page(tuple(range(1, 12)))))
        self.assertEqual(self.db.scan(TableName=self.table)["Count"], 13)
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
        self.assertEqual(self.db.scan(TableName=self.table)["Count"], 2 + 2 * len(jobs))

    def test_gsi1_indexes_baseline_and_new_postings_by_published_at_not_first_seen(self):
        self.store.run(FakeClient(custom_page([
            (1, "Junior Engineer", "USA", "2026-11-25 10:00:00"),
            (2, "Software Intern", "Remote", "2026-12-01 10:00:00"),
        ])))
        self.now += 3600
        self.worker().run(FakeClient(custom_page([
            (3, "New Grad SWE", "Canada", "2026-11-29T05:00:00-05:00"),
            (4, "Backend Engineer", "USA", "2026-12-02T10:00:00Z"),
        ])))
        rows = self.db.query(
            TableName=self.table,
            IndexName="GSI1",
            KeyConditionExpression="GSI1PK = :pk AND GSI1SK >= :cutoff",
            ExpressionAttributeValues=encode({":pk": recent_postings_gsi1pk(SOURCE_ID), ":cutoff": "2026-11-28T00:00:00Z"}),
            ScanIndexForward=False,
        )["Items"]
        decoded = [decode(r) for r in rows]
        self.assertEqual([r["GSI1SK"].split("#")[1] for r in decoded], ["jobicy.4", "jobicy.2", "jobicy.3"])
        self.assertEqual(decoded[0]["GSI1SK"], "2026-12-02T10:00:00Z#jobicy.4")
        self.assertNotIn("description", decoded[0])
        self.assertEqual(decoded[0]["availability"], "advertised")
        self.assertIn("expiresAt", decoded[0])
        # Replay updates nothing about firstSeenAt or publishedAt.
        first_seen_before = self.item(jobicy_posting(3))["firstSeenAt"]
        self.now += 86400
        self.worker().run(FakeClient(custom_page([(3, "Changed Title", "UK", "2026-12-03 00:00:00")])))
        replayed = self.item(jobicy_posting(3))
        self.assertEqual(replayed["firstSeenAt"], first_seen_before)
        self.assertEqual(replayed["publishedAt"], "2026-11-29T10:00:00Z")
        self.assertEqual(replayed["GSI1SK"], "2026-11-29T10:00:00Z#jobicy.3")

    def test_unparseable_pubdate_falls_back_to_first_seen_without_failing_page(self):
        self.logs.clear()
        self.store.run(FakeClient(custom_page([
            (1, "Confidential Role", "USA", "not-a-valid-date"),
            (2, "Software Engineer", "USA", "2026-11-27 12:00:00"),
        ])))
        expected_iso = datetime.fromtimestamp(self.now, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        fallback_row = self.item(jobicy_posting(1))
        self.assertEqual(fallback_row["publishedAt"], expected_iso)
        self.assertEqual(fallback_row["publishedAtSource"], "firstSeen")
        self.assertEqual(fallback_row["GSI1SK"], f"{expected_iso}#jobicy.1")
        normal_row = self.item(jobicy_posting(2))
        self.assertEqual(normal_row["publishedAt"], "2026-11-27T12:00:00Z")
        self.assertNotIn("publishedAtSource", normal_row)
        warnings = [json.loads(line) for line in self.logs if json.loads(line).get("event") == "pubdate_fallback"]
        self.assertEqual(len(warnings), 1)
        self.assertEqual(warnings[0]["sourceId"], SOURCE_ID)
        self.assertEqual(warnings[0]["postingKey"], "jobicy.1")
        joined_logs = "\n".join(self.logs)
        self.assertNotIn("not-a-valid-date", joined_logs)
        self.assertNotIn("Confidential Role", joined_logs)
        self.assertNotIn("Build APIs", joined_logs)

    def test_offset_overflow_falls_back_without_losing_next_posting(self):
        self.store.run(FakeClient(custom_page([
            (1, "Overflow", "USA", "9999-12-31T23:59:59-01:00"),
            (2, "Valid", "USA", "2026-11-27T12:00:00Z"),
        ])))
        row = self.item(jobicy_posting(1))
        expected = datetime.fromtimestamp(self.now, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        self.assertEqual((row["publishedAt"], row["publishedAtSource"]), (expected, "firstSeen"))
        self.assertEqual(self.item(jobicy_posting(2))["publishedAt"], "2026-11-27T12:00:00Z")

    def test_at_most_daily_sighting_refresh_and_retention(self):
        self.store.run(FakeClient(page((1,))))
        initial = self.item(jobicy_posting(1))
        self.assertEqual(initial["lastSeenAt"], self.now)
        self.assertEqual(initial["expiresAt"], self.now + RETENTION_SECONDS)
        # Same UTC day replay skips posting transaction writes completely.
        self.now += 3600
        tx_calls = []
        original_tx = self.db.transact_write_items
        def track_tx(**kwargs):
            tx_calls.append(kwargs)
            return original_tx(**kwargs)
        with patch.object(self.db, "transact_write_items", side_effect=track_tx):
            self.worker().run(FakeClient(page((1,))))
        # Only the completion checkpoint/Source health transaction runs; zero posting writes.
        self.assertEqual(len(tx_calls), 1)
        self.assertEqual(tx_calls[0]["TransactItems"][0]["Update"]["Key"], encode(discovery_checkpoint()))
        same_day = self.item(jobicy_posting(1))
        self.assertEqual(same_day["lastSeenAt"], initial["lastSeenAt"])
        self.assertEqual(same_day["expiresAt"], initial["expiresAt"])
        # Next UTC day refreshes both lastSeenAt and expiresAt while keeping firstSeenAt.
        self.now += 86400
        self.worker().run(FakeClient(page((1,))))
        next_day = self.item(jobicy_posting(1))
        self.assertEqual(next_day["firstSeenAt"], initial["firstSeenAt"])
        self.assertEqual(next_day["lastSeenAt"], self.now)
        self.assertEqual(next_day["expiresAt"], self.now + RETENTION_SECONDS)

    def test_source_meta_preserves_config_and_tracks_health_transactionally(self):
        custom_meta = {**source_meta(SOURCE_ID), "itemType": "Source", "provider": "jobicy",
                       "visibility": "catalog", "displayName": "Custom Jobicy", "enabled": False}
        self.db.put_item(TableName=self.table, Item=encode(custom_meta))
        # Failure records bounded lastErrorCode fenced on DISCOVERY.
        with self.assertRaises(FeedError):
            self.store.run(FakeClient(FeedError("sensitive feed message")))
        failed_meta = self.item(source_meta(SOURCE_ID))
        self.assertEqual(failed_meta["displayName"], "Custom Jobicy")
        self.assertFalse(failed_meta["enabled"])
        self.assertEqual(failed_meta["lastErrorCode"], "FeedError")
        self.assertNotIn("lastSuccessAt", failed_meta)
        # Intermediate page checkpoint does NOT clear lastErrorCode or update lastSuccessAt prematurely.
        self.worker().run(FakeClient(page((1,), cursor="c1")), max_pages=1)
        mid_meta = self.item(source_meta(SOURCE_ID))
        self.assertEqual(mid_meta["lastErrorCode"], "FeedError")
        self.assertNotIn("lastSuccessAt", mid_meta)
        # Completion transaction rollback leaves both DISCOVERY and Source META unchanged.
        original_tx = self.db.transact_write_items
        def fail_completion(**kwargs):
            if any(action.get("Update", {}).get("Key") == encode(discovery_checkpoint())
                   for action in kwargs["TransactItems"]):
                raise RuntimeError("completion tx failure")
            return original_tx(**kwargs)
        with patch.object(self.db, "transact_write_items", side_effect=fail_completion), self.assertRaises(RuntimeError):
            self.worker().run(FakeClient(page((2,))))
        rolled_back = self.item(source_meta(SOURCE_ID))
        self.assertEqual(rolled_back["lastErrorCode"], "RuntimeError")
        self.assertNotIn("lastSuccessAt", rolled_back)
        self.assertFalse(self.item(discovery_checkpoint()).get("baselineComplete", False))
        # Subsequent completion atomically updates Source META health and clears lastErrorCode.
        self.worker().run(FakeClient(page((2,))))
        healthy = self.item(source_meta(SOURCE_ID))
        self.assertEqual(healthy["lastSuccessAt"], self.now)
        self.assertNotIn("lastErrorCode", healthy)
        self.assertEqual(healthy["displayName"], "Custom Jobicy")
        self.assertFalse(healthy["enabled"])
        # Stale worker that lost its lease cannot overwrite Source META error.
        stale = self.worker()
        stale.claim()
        self.now += 181
        newer = self.worker()
        newer.claim()
        stale.record_error("StaleError")
        self.assertNotIn("lastErrorCode", self.item(source_meta(SOURCE_ID)))
        newer.release()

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

    @patch.dict(os.environ, {"TABLE_NAME": "table", "SCRAPE_QUEUE_URL": "queue", "DISCOVERY_LEASE_SECONDS": "180"})
    def test_lease_must_outlast_actual_lambda_timeout(self):
        context = Mock(function_name="froop-test")
        context.get_remaining_time_in_millis.return_value = 180000
        with self.assertRaises(ValueError):
            lambda_handler({"Records": [self.record]}, context)

    @patch.dict(os.environ, {"TABLE_NAME": "table", "SCRAPE_QUEUE_URL": "queue"})
    @patch("handler.boto3.client")
    @patch("handler.process", return_value={"status": "complete", "sourceId": SOURCE_ID, "pages": 1,
                                            "baselineComplete": False, "newPostings": 3})
    def test_success_logs_source_id_and_postings_found_metric(self, process_mock, client_mock):
        context = Mock(function_name="froop-test")
        context.get_remaining_time_in_millis.return_value = 120000
        with patch("builtins.print") as log:
            result = lambda_handler({"Records": [self.record]}, context)
        self.assertEqual(result, {"batchItemFailures": []})
        logged = [json.loads(call.args[0]) for call in log.call_args_list]
        self.assertEqual(logged[0]["sourceId"], SOURCE_ID)
        self.assertEqual(logged[0]["newPostings"], 3)
        self.assertEqual(logged[0]["service"], "scraper")
        self.assertEqual(logged[1]["PostingsFound"], 3)
        emf = logged[1]["_aws"]["CloudWatchMetrics"][0]
        self.assertEqual((emf["Namespace"], emf["Dimensions"]), ("Froop/Discovery", [[]]))  # OPS-T08 standard metric

    @patch.dict(os.environ, {"TABLE_NAME": "table", "SCRAPE_QUEUE_URL": "queue"})
    @patch("handler.boto3.client")
    @patch("handler.process", side_effect=FeedError("private description someone@example.com"))
    def test_failure_log_has_type_and_location_only_and_failed_records_keeps_alarm_dimension(self, _p, _c):
        context = Mock(function_name="froop-test")
        context.get_remaining_time_in_millis.return_value = 120000
        with patch("builtins.print") as log:
            lambda_handler({"Records": [self.record]}, context)
        text = " ".join(call.args[0] for call in log.call_args_list)
        self.assertNotIn("private description", text)
        self.assertNotIn("someone@", text)
        failure, metric = [json.loads(call.args[0]) for call in log.call_args_list]
        self.assertEqual((failure["message"], failure["errorType"], failure["sourceId"]),
                         ("jobicy_discovery_failed", "FeedError", SOURCE_ID))
        self.assertEqual(metric["FailedRecords"], 1)
        self.assertEqual(metric["FunctionName"], "froop-test")
        self.assertEqual(metric["_aws"]["CloudWatchMetrics"][0]["Dimensions"], [[], ["FunctionName"]])
