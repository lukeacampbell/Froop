"""WEB-T10: one test class per acceptance criterion.

The real regeneration store and the real experience bank package run against moto's
DynamoDB and S3, on the shared table definition, with keys from `froop_keys`. Only the
match queue is a fake, so a test can see what was sent, or make sending fail.
"""
import json
import os
import unittest
from datetime import datetime, timezone
from unittest.mock import patch

import boto3
from boto3.dynamodb.types import TypeDeserializer
from botocore.exceptions import ClientError
from experience_bank import ExperienceBank
from froop_keys import match, match_regeneration_work_id, regeneration_request, upload_regeneration_work_id, work
from froop_keys.testing import create_table
from moto import mock_aws

from froop_api.deps import get_bank, get_regeneration_store
from froop_api.regeneration import RegenerationStore
from handler import app
from tests.helpers import OTHER_SUB, SUB, invoke

BUCKET = "froop-test-uploads"
KEY = "3f2b8c1e-7a4d-4e6b-9c0d-1a2b3c4d5e6f"
OTHER_KEY = "9a8b7c6d-5e4f-4a3b-8c2d-1e0f9a8b7c6d"
POSTING = "jobicy.42"
_plain = TypeDeserializer().deserialize


class FakeQueue:
    def __init__(self):
        self.sent = []
        self.fail = False

    def send_message(self, QueueUrl, MessageBody):
        if self.fail:
            raise ClientError({"Error": {"Code": "ServiceUnavailable", "Message": "down"}}, "SendMessage")
        self.sent.append((QueueUrl, json.loads(MessageBody)))


class RegenTestCase(unittest.TestCase):
    def setUp(self):
        env = {"AWS_DEFAULT_REGION": "us-east-1", "AWS_ACCESS_KEY_ID": "testing", "AWS_SECRET_ACCESS_KEY": "testing"}
        self.enterContext(patch.dict(os.environ, env))
        self.enterContext(mock_aws())
        self.client = boto3.client("dynamodb")
        self.table_name = create_table(self.client)
        table = boto3.resource("dynamodb").Table(self.table_name)
        s3 = boto3.client("s3")
        s3.create_bucket(Bucket=BUCKET)
        now = datetime(2026, 12, 6, 12, 0, tzinfo=timezone.utc).timestamp()
        self.bank = ExperienceBank(table, s3, BUCKET, clock=lambda: now)
        self.queue = FakeQueue()
        self.store = RegenerationStore(self.client, self.table_name, sqs=self.queue, queue_url="https://sqs.test/match",
                                       clock=lambda: now)
        self.enterContext(patch.dict(app.dependency_overrides, {
            get_bank: lambda: self.bank, get_regeneration_store: lambda: self.store}))

    # --- helpers --------------------------------------------------------------------------

    def items(self):
        rows = self.client.scan(TableName=self.table_name, ConsistentRead=True)["Items"]
        return [{k: _plain(v) for k, v in row.items()} for row in rows]

    def get(self, key):
        row = self.client.get_item(TableName=self.table_name, Key={k: {"S": v} for k, v in key.items()},
                                   ConsistentRead=True).get("Item")
        return {k: _plain(v) for k, v in row.items()} if row else None

    def work_items(self):
        return [i for i in self.items() if i.get("itemType") == "Work"]

    def seed_match(self, sub=SUB, posting_key=POSTING, **fields):
        item = {**match(sub, posting_key), "itemType": "Match", "postingKey": posting_key, "generation": 1,
                "renderStatus": "rendered", **fields}
        boto3.resource("dynamodb").Table(self.table_name).put_item(Item=item)

    def regenerate(self, posting_key=POSTING, key=KEY, sub=SUB):
        headers = {} if key is None else {"Idempotency-Key": key}
        return invoke("POST", f"/matches/{posting_key}/regenerate", sub=sub, headers=headers)


class Criterion1UploadWritesTheCommandFirst(RegenTestCase):
    def test_regenerate_true_writes_the_upload_command_for_the_new_doc(self):
        status, payload = invoke("POST", "/uploads", sub=SUB, body={"regenerate": True})
        self.assertEqual(status, 200)
        doc_id = payload["docId"]
        work_id = upload_regeneration_work_id(doc_id)
        command = self.get(work(SUB, work_id))
        self.assertEqual(command["workType"], "upload_regenerate")
        self.assertEqual(command["targetDocId"], doc_id)
        self.assertEqual(command["requestId"], work_id)
        self.assertEqual((command["state"], command["reason"]), ("pending", "regenerate"))
        self.assertEqual(self.queue.sent, [("https://sqs.test/match", {"schemaVersion": 1, "sub": SUB, "workId": work_id})])

    def test_the_command_is_written_before_the_answer(self):
        order = []
        real = self.store.request_upload
        with patch.object(self.store, "request_upload", side_effect=lambda *a: (order.append("command"), real(*a))[1]):
            status, _ = invoke("POST", "/uploads", sub=SUB, body={"regenerate": True})
        order.append("answered")
        self.assertEqual((status, order), (200, ["command", "answered"]))

    def test_regenerate_false_or_absent_writes_no_command(self):
        for body in ({"regenerate": False}, None):
            with self.subTest(body=body):
                status, _ = invoke("POST", "/uploads", sub=SUB, body=body)
                self.assertEqual(status, 200)
                self.assertEqual(self.work_items(), [])
        self.assertEqual(self.queue.sent, [])

    def test_the_upload_record_keeps_the_choice_for_display(self):
        _, payload = invoke("POST", "/uploads", sub=SUB, body={"regenerate": True})
        upload = [i for i in self.items() if i.get("itemType") == "Upload" and i["docId"] == payload["docId"]][0]
        self.assertIs(upload["regenerate"], True)

    def test_a_repeat_for_the_same_doc_is_a_no_op(self):
        self.store.request_upload(SUB, "doc7")
        before = self.work_items()
        self.store.request_upload(SUB, "doc7")
        self.assertEqual(self.work_items(), before)


class Criterion2NoLinkWithoutTheCommand(RegenTestCase):
    def test_a_failed_write_is_an_error_and_returns_no_link(self):
        error = ClientError({"Error": {"Code": "ProvisionedThroughputExceededException", "Message": "slow down"}},
                            "PutItem")
        with patch.object(self.store.client, "put_item", side_effect=error):
            status, payload = invoke("POST", "/uploads", sub=SUB, body={"regenerate": True})
        self.assertEqual(status, 500)
        self.assertEqual(payload, {"error": {"code": "internal_error", "message": "Something went wrong."}})
        self.assertEqual(self.work_items(), [])


class Criterion3KeyRequired(RegenTestCase):
    def test_missing_or_non_uuid_key_is_400_and_writes_nothing(self):
        self.seed_match()
        before = self.items()
        for key in (None, "", "abc", "3f2b8c1e-7a4d-4e6b-9c0d", KEY + "0"):
            with self.subTest(key=key):
                status, payload = self.regenerate(key=key)
                self.assertEqual(status, 400)
                self.assertEqual(payload["error"]["code"], "invalid_request")
        self.assertEqual(self.items(), before)
        self.assertEqual(self.queue.sent, [])


class Criterion4AdmitsInOneWrite(RegenTestCase):
    def test_own_match_is_admitted_with_the_key_as_request_id(self):
        self.seed_match()
        status, payload = self.regenerate()
        self.assertEqual((status, payload), (202, {"requestId": KEY}))
        work_id = match_regeneration_work_id(KEY, POSTING)
        command = self.get(work(SUB, work_id))
        self.assertEqual(command["workType"], "per_match_regenerate")
        self.assertEqual((command["requestId"], command["postingKey"], command["generation"]), (KEY, POSTING, 2))
        self.assertEqual(command["state"], "pending")
        request = self.get(regeneration_request(SUB, KEY))
        self.assertEqual((request["itemType"], request["postingKey"], request["workId"]),
                         ("RegenerationRequest", POSTING, work_id))
        claimed = self.get(match(SUB, POSTING))
        self.assertEqual(claimed["activeRegenerationRequestId"], KEY)
        self.assertEqual((claimed["generation"], claimed["activeRegenerationGeneration"]), (2, 2))
        self.assertEqual(self.queue.sent, [("https://sqs.test/match", {"schemaVersion": 1, "sub": SUB, "workId": work_id})])

    def test_the_three_writes_are_one_transaction(self):
        self.seed_match()
        with patch.object(self.store.client, "transact_write_items", wraps=self.store.client.transact_write_items) as spy:
            self.regenerate()
        items = spy.call_args.kwargs["TransactItems"]
        self.assertEqual([next(iter(i)) for i in items], ["Put", "Put", "Update"])

    def test_a_match_without_a_generation_counts_as_generation_1(self):
        item = {**match(SUB, POSTING), "itemType": "Match", "postingKey": POSTING, "renderStatus": "rendered"}
        boto3.resource("dynamodb").Table(self.table_name).put_item(Item=item)
        self.assertEqual(self.regenerate(), (202, {"requestId": KEY}))
        claimed = self.get(match(SUB, POSTING))
        self.assertEqual((claimed["generation"], claimed["activeRegenerationGeneration"]), (2, 2))
        self.assertEqual(self.get(work(SUB, match_regeneration_work_id(KEY, POSTING)))["generation"], 2)

    def test_an_upper_case_key_is_the_same_request(self):
        self.seed_match()
        self.assertEqual(self.regenerate(key=KEY.upper()), (202, {"requestId": KEY}))
        self.assertEqual(self.regenerate(key=KEY), (202, {"requestId": KEY}))
        self.assertEqual(len(self.work_items()), 1)

    def test_a_match_that_does_not_exist_or_is_another_students_is_404(self):
        self.seed_match(sub=OTHER_SUB)
        before = self.items()
        for posting_key in (POSTING, "jobicy.404", "not*a*key"):
            with self.subTest(posting_key=posting_key):
                status, payload = self.regenerate(posting_key=posting_key)
                self.assertEqual(status, 404)
                self.assertEqual(payload["error"]["code"], "not_found")
        self.assertEqual(self.items(), before)

    def test_a_concurrent_change_is_read_again_not_overwritten(self):
        # Another writer raises the generation between this request's read and its write.
        self.seed_match()
        real = self.store.client.transact_write_items
        calls = []

        def bump_first(**kwargs):
            if not calls:
                self.seed_match(generation=5)
            calls.append(1)
            return real(**kwargs)

        with patch.object(self.store.client, "transact_write_items", side_effect=bump_first):
            self.assertEqual(self.regenerate(), (202, {"requestId": KEY}))
        self.assertEqual(len(calls), 2)
        self.assertEqual(self.get(match(SUB, POSTING))["generation"], 6)
        self.assertEqual(self.get(work(SUB, match_regeneration_work_id(KEY, POSTING)))["generation"], 6)


class Criterion5SameKeySameMatchReplays(RegenTestCase):
    def test_the_same_key_returns_the_same_202_and_writes_nothing_new(self):
        self.seed_match()
        first = self.regenerate()
        before = self.items()
        self.assertEqual(self.regenerate(), first)
        self.assertEqual(self.items(), before)
        self.assertEqual(len(self.queue.sent), 1)


    def other_request_with_the_same_key(self):
        """A second store on the same table: the first request's twin, sending the same key."""
        return RegenerationStore(self.client, self.table_name, sqs=self.queue, queue_url="https://sqs.test/match",
                                 clock=self.store.clock)

    def test_a_twin_that_commits_between_the_key_read_and_the_match_read_still_gets_202(self):
        # B reads no request item; A commits; B then reads a match busy with A's (same) key.
        self.seed_match()
        twin = self.other_request_with_the_same_key()
        real_get = self.store._get
        match_key = match(SUB, POSTING)

        def get(key):
            if key == match_key and not twin_ran:
                twin_ran.append(twin.request_match(SUB, POSTING, KEY))
            return real_get(key)

        twin_ran = []
        with patch.object(self.store, "_get", side_effect=get):
            self.assertEqual(self.regenerate(), (202, {"requestId": KEY}))
        self.assertEqual(twin_ran, [KEY])
        self.assertEqual(len(self.work_items()), 1)
        self.assertEqual(len(self.queue.sent), 1)

    def test_a_twin_that_commits_between_the_match_read_and_the_write_still_gets_202(self):
        # B's transaction is cancelled by A's request-key put and claim; B reads again and replays.
        self.seed_match()
        twin = self.other_request_with_the_same_key()
        real = self.store.client.transact_write_items
        calls = []

        def twin_first(**kwargs):
            if not calls:  # the twin shares this client, so mark first: its own write goes straight through
                calls.append("running")
                calls[0] = twin.request_match(SUB, POSTING, KEY)
            return real(**kwargs)

        with patch.object(self.store.client, "transact_write_items", side_effect=twin_first):
            self.assertEqual(self.regenerate(), (202, {"requestId": KEY}))
        self.assertEqual(calls, [KEY])
        self.assertEqual(len(self.work_items()), 1)
        self.assertEqual(self.get(match(SUB, POSTING))["generation"], 2)

    def test_another_key_racing_in_the_same_window_is_still_409(self):
        self.seed_match()
        twin = self.other_request_with_the_same_key()
        real_get = self.store._get
        match_key = match(SUB, POSTING)
        ran = []

        def get(key):
            if key == match_key and not ran:
                ran.append(twin.request_match(SUB, POSTING, OTHER_KEY))
            return real_get(key)

        with patch.object(self.store, "_get", side_effect=get):
            status, payload = self.regenerate()
        self.assertEqual((status, payload["error"]["code"]), (409, "regeneration_in_progress"))
        self.assertIsNone(self.get(regeneration_request(SUB, KEY)))


class Criterion6ConflictsAre409(RegenTestCase):
    def test_another_key_while_one_is_active_is_409(self):
        self.seed_match()
        self.regenerate()
        before = self.items()
        status, payload = self.regenerate(key=OTHER_KEY)
        self.assertEqual(status, 409)
        self.assertEqual(payload["error"]["code"], "regeneration_in_progress")
        self.assertEqual(self.items(), before)

    def test_a_key_used_for_another_match_is_409(self):
        self.seed_match()
        self.seed_match(posting_key="jobicy.43")
        self.regenerate()
        before = self.items()
        status, payload = self.regenerate(posting_key="jobicy.43")
        self.assertEqual(status, 409)
        self.assertEqual(payload["error"]["code"], "idempotency_key_reused")
        self.assertEqual(self.items(), before)
        self.assertNotIn("activeRegenerationRequestId", self.get(match(SUB, "jobicy.43")))

    def test_the_same_key_from_another_student_is_their_own_request(self):
        self.seed_match()
        self.seed_match(sub=OTHER_SUB)
        self.regenerate()
        self.assertEqual(self.regenerate(sub=OTHER_SUB), (202, {"requestId": KEY}))


class Criterion7SendingIsBestEffort(RegenTestCase):
    def test_a_failed_send_still_returns_202_and_leaves_the_work(self):
        self.seed_match()
        self.queue.fail = True
        with self.assertLogs("froop_api.regeneration", level="WARNING") as logs:
            status, payload = self.regenerate()
        self.assertEqual((status, payload), (202, {"requestId": KEY}))
        command = self.get(work(SUB, match_regeneration_work_id(KEY, POSTING)))
        self.assertEqual(command["state"], "pending")
        self.assertIn("match_queue_send_failed", logs.output[0])
        self.assertNotIn(SUB, logs.output[0])
        line = json.loads(logs.records[0].getMessage())  # OPS-T08: written by libs/froop_logging
        self.assertEqual((line["service"], line["level"], line["message"]), ("api", "WARNING", "match_queue_send_failed"))

    def test_a_failed_send_after_an_upload_still_returns_the_link(self):
        self.queue.fail = True
        with self.assertLogs("froop_api.regeneration", level="WARNING"):
            status, payload = invoke("POST", "/uploads", sub=SUB, body={"regenerate": True})
        self.assertEqual(status, 200)
        self.assertIn("upload", payload)
        self.assertEqual(len(self.work_items()), 1)

    def test_without_a_queue_the_work_waits_for_recovery(self):
        self.store.sqs = self.store.queue_url = None
        self.seed_match()
        self.assertEqual(self.regenerate(), (202, {"requestId": KEY}))
        self.assertEqual(len(self.work_items()), 1)


class SentMarker(RegenTestCase):
    """DB-I04 `matchQueueSentAt` on regeneration work: set once SQS accepts the reference."""

    SENT_AT = int(datetime(2026, 12, 6, 12, 0, tzinfo=timezone.utc).timestamp())

    def per_match_command(self):
        return self.get(work(SUB, match_regeneration_work_id(KEY, POSTING)))

    def test_a_sent_per_match_command_is_stamped_with_the_time(self):
        self.seed_match()
        self.regenerate()
        self.assertEqual(self.per_match_command()["matchQueueSentAt"], self.SENT_AT)
        self.assertEqual(self.per_match_command()["state"], "pending")

    def test_a_sent_upload_command_is_stamped(self):
        _, payload = invoke("POST", "/uploads", sub=SUB, body={"regenerate": True})
        command = self.get(work(SUB, upload_regeneration_work_id(payload["docId"])))
        self.assertEqual(command["matchQueueSentAt"], self.SENT_AT)

    def test_a_failed_send_leaves_no_stamp_so_recovery_sends_it(self):
        self.seed_match()
        self.queue.fail = True
        with self.assertLogs("froop_api.regeneration", level="WARNING"):
            self.regenerate()
        self.assertNotIn("matchQueueSentAt", self.per_match_command())

    def test_without_a_queue_there_is_no_stamp(self):
        self.store.sqs = self.store.queue_url = None
        self.seed_match()
        self.regenerate()
        self.assertNotIn("matchQueueSentAt", self.per_match_command())

    def test_a_command_the_matcher_already_claimed_is_not_stamped(self):
        # The consumer can take the lease between the send and the stamp. The marker is then its own.
        self.seed_match()
        key = work(SUB, match_regeneration_work_id(KEY, POSTING))
        table = boto3.resource("dynamodb").Table(self.table_name)

        def claim(QueueUrl, MessageBody):
            table.update_item(Key=key, UpdateExpression="SET #s = :ranking",
                              ExpressionAttributeNames={"#s": "state"}, ExpressionAttributeValues={":ranking": "ranking"})

        with patch.object(self.queue, "send_message", side_effect=claim):
            self.assertEqual(self.regenerate(), (202, {"requestId": KEY}))
        command = self.per_match_command()
        self.assertEqual(command["state"], "ranking")
        self.assertNotIn("matchQueueSentAt", command)

    def test_late_ack_does_not_stamp_a_requeued_command(self):
        self.seed_match()
        key = work(SUB, match_regeneration_work_id(KEY, POSTING))
        table = boto3.resource("dynamodb").Table(self.table_name)

        def claim_and_requeue(**kwargs):
            # Persist the state left by a claim followed by a return to pending.
            table.update_item(Key=key, UpdateExpression="ADD leaseGeneration :one",
                              ExpressionAttributeValues={":one": 1})

        with patch.object(self.queue, "send_message", side_effect=claim_and_requeue):
            self.assertEqual(self.regenerate(), (202, {"requestId": KEY}))
        self.assertNotIn("matchQueueSentAt", self.per_match_command())

    def test_a_replay_sends_and_stamps_nothing_more(self):
        self.seed_match()
        self.regenerate()
        table = boto3.resource("dynamodb").Table(self.table_name)
        table.update_item(Key=work(SUB, match_regeneration_work_id(KEY, POSTING)),
                          UpdateExpression="SET matchQueueSentAt = :earlier", ExpressionAttributeValues={":earlier": 1})
        self.assertEqual(self.regenerate(), (202, {"requestId": KEY}))
        self.assertEqual(self.per_match_command()["matchQueueSentAt"], 1)
        self.assertEqual(len(self.queue.sent), 1)

    def test_a_failed_stamp_still_returns_202_and_logs_without_the_sub(self):
        self.seed_match()
        real = self.store.client.update_item

        def fail_stamp(**kwargs):
            if "matchQueueSentAt" in kwargs.get("UpdateExpression", ""):
                raise ClientError({"Error": {"Code": "ProvisionedThroughputExceededException", "Message": "busy"}}, "UpdateItem")
            return real(**kwargs)

        with patch.object(self.store.client, "update_item", side_effect=fail_stamp), \
                self.assertLogs("froop_api.regeneration", level="WARNING") as logs:
            self.assertEqual(self.regenerate(), (202, {"requestId": KEY}))
        self.assertIn("match_queue_stamp_failed", logs.output[0])
        self.assertNotIn(SUB, logs.output[0])
        self.assertEqual(len(self.queue.sent), 1)
        self.assertNotIn("matchQueueSentAt", self.per_match_command())


class Criterion8NotWhileRendering(RegenTestCase):
    def test_a_pending_render_is_409_and_writes_nothing(self):
        self.seed_match(renderStatus="pending")
        before = self.items()
        status, payload = self.regenerate()
        self.assertEqual(status, 409)
        self.assertEqual(payload["error"]["code"], "render_in_progress")
        self.assertEqual(self.items(), before)
        self.assertEqual(self.queue.sent, [])

    def test_a_render_that_starts_between_read_and_write_is_caught_by_the_write(self):
        self.seed_match()
        real = self.store.client.transact_write_items

        def render_starts(**kwargs):
            self.seed_match(renderStatus="pending")
            return real(**kwargs)

        with patch.object(self.store.client, "transact_write_items", side_effect=render_starts):
            status, payload = self.regenerate()
        self.assertEqual((status, payload["error"]["code"]), (409, "render_in_progress"))
        self.assertIsNone(self.get(regeneration_request(SUB, KEY)))
