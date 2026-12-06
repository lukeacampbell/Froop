"""WEB-T09: one test class per acceptance criterion.

DynamoDB is moto's, built from the shared table definition (`froop_keys.testing`).
"""
import os
import unittest
from unittest.mock import patch

import boto3
import froop_keys
from froop_keys.testing import create_table
from moto import mock_aws

from froop_api.applied import AppliedStore
from froop_api.deps import get_applied_store
from handler import app
from tests.helpers import OTHER_SUB, SUB, invoke

KEY = "jobicy.123"
FIRST = "2026-12-06T12:00:00Z"
LATER = "2026-12-07T08:30:00Z"


def match_item(sub, posting_key=KEY, **extra):
    return {
        **froop_keys.match(sub, posting_key),
        **froop_keys.match_feed_gsi3(sub, "2026-12-05T10:00:00.000Z", posting_key),
        "itemType": "Match", "postingKey": posting_key, "createdAt": "2026-12-05T10:00:00.000Z",
        "renderStatus": "rendered", "renderReason": None, "generation": 2, "requestId": "req-1",
        "pdfKey": f"resume/{sub}/{posting_key}/g2.pdf", "notifyStatus": "sent", "sentAt": "2026-12-05T10:05:00Z",
        "deliveryMode": "daily", "postingSnapshot": {"title": "Software Engineer"}, **extra,
    }


class AppliedTestCase(unittest.TestCase):
    def setUp(self):
        env = {"AWS_DEFAULT_REGION": "us-east-1", "AWS_ACCESS_KEY_ID": "testing", "AWS_SECRET_ACCESS_KEY": "testing"}
        self.enterContext(patch.dict(os.environ, env))
        self.enterContext(mock_aws())
        name = create_table(boto3.client("dynamodb"))
        self.table = boto3.resource("dynamodb").Table(name)
        self.clock_value = FIRST
        self.store = AppliedStore(self.table, clock=lambda: self.clock_value)
        self.enterContext(patch.dict(app.dependency_overrides, {get_applied_store: lambda: self.store}))
        self.table.put_item(Item=match_item(SUB))
        self.table.put_item(Item=match_item(OTHER_SUB))

    def item(self, sub=SUB, posting_key=KEY):
        return self.table.get_item(Key=froop_keys.match(sub, posting_key), ConsistentRead=True).get("Item")

    def everything(self):
        return sorted(self.table.scan(ConsistentRead=True)["Items"], key=lambda i: (i["PK"], i["SK"]))


class Criterion1MarkApplied(AppliedTestCase):
    def test_put_sets_applied_at_and_returns_it(self):
        status, payload = invoke("PUT", f"/matches/{KEY}/applied", sub=SUB)
        self.assertEqual((status, payload), (200, {"appliedAt": FIRST}))
        self.assertEqual(self.item()["appliedAt"], FIRST)


class Criterion2RepeatKeepsTheFirstTime(AppliedTestCase):
    def test_a_repeat_returns_the_first_time_and_changes_nothing(self):
        invoke("PUT", f"/matches/{KEY}/applied", sub=SUB)
        stored = self.item()
        self.clock_value = LATER
        status, payload = invoke("PUT", f"/matches/{KEY}/applied", sub=SUB)
        self.assertEqual((status, payload), (200, {"appliedAt": FIRST}))
        self.assertEqual(self.item(), stored)

    def test_marking_again_after_clearing_sets_a_new_time(self):
        invoke("PUT", f"/matches/{KEY}/applied", sub=SUB)
        invoke("DELETE", f"/matches/{KEY}/applied", sub=SUB)
        self.clock_value = LATER
        _, payload = invoke("PUT", f"/matches/{KEY}/applied", sub=SUB)
        self.assertEqual(payload, {"appliedAt": LATER})


class Criterion3ClearApplied(AppliedTestCase):
    def test_delete_clears_it_and_returns_204(self):
        invoke("PUT", f"/matches/{KEY}/applied", sub=SUB)
        status, payload = invoke("DELETE", f"/matches/{KEY}/applied", sub=SUB)
        self.assertEqual((status, payload), (204, None))
        self.assertNotIn("appliedAt", self.item())

    def test_delete_is_204_when_it_was_not_set(self):
        before = self.item()
        status, _ = invoke("DELETE", f"/matches/{KEY}/applied", sub=SUB)
        self.assertEqual(status, 204)
        self.assertEqual(self.item(), before)


class Criterion4NoSuchMatch(AppliedTestCase):
    def test_a_match_that_does_not_exist_is_404_and_is_not_created(self):
        before = self.everything()
        for method in ("PUT", "DELETE"):
            with self.subTest(method=method):
                status, payload = invoke(method, "/matches/jobicy.999/applied", sub=SUB)
                self.assertEqual(status, 404)
                self.assertEqual(payload["error"]["code"], "not_found")
        self.assertEqual(self.everything(), before)

    def test_another_students_match_is_404_and_untouched(self):
        self.table.delete_item(Key=froop_keys.match(SUB, KEY))
        before = self.everything()
        for method in ("PUT", "DELETE"):
            with self.subTest(method=method):
                status, _ = invoke(method, f"/matches/{KEY}/applied", sub=SUB)
                self.assertEqual(status, 404)
        self.assertEqual(self.everything(), before)
        self.assertNotIn("appliedAt", self.item(OTHER_SUB))

    def test_a_posting_key_that_is_not_a_valid_key_is_404(self):
        for bad in ["a" * 201, "has space", "semi;colon"]:
            with self.subTest(key=bad):
                status, _ = invoke("PUT", f"/matches/{bad}/applied", sub=SUB)
                self.assertEqual(status, 404)


class Criterion5NothingElseChanges(AppliedTestCase):
    def test_put_changes_only_applied_at(self):
        before = self.item()
        invoke("PUT", f"/matches/{KEY}/applied", sub=SUB)
        after = dict(self.item())
        self.assertEqual(after.pop("appliedAt"), FIRST)
        self.assertEqual(after, before)

    def test_delete_changes_only_applied_at(self):
        self.table.put_item(Item=match_item(SUB, appliedAt=FIRST))
        before = {k: v for k, v in self.item().items() if k != "appliedAt"}
        invoke("DELETE", f"/matches/{KEY}/applied", sub=SUB)
        self.assertEqual(self.item(), before)

    def test_delivery_state_and_the_other_students_match_are_untouched(self):
        other_before = self.item(OTHER_SUB)
        invoke("PUT", f"/matches/{KEY}/applied", sub=SUB)
        invoke("DELETE", f"/matches/{KEY}/applied", sub=SUB)
        item = self.item()
        self.assertEqual((item["notifyStatus"], item["renderStatus"], item["generation"]), ("sent", "rendered", 2))
        self.assertEqual(self.item(OTHER_SUB), other_before)

    def test_a_sub_in_the_query_is_ignored_and_an_unsigned_request_changes_nothing(self):
        invoke("PUT", f"/matches/{KEY}/applied", sub=SUB, query=f"sub={OTHER_SUB}")
        self.assertNotIn("appliedAt", self.item(OTHER_SUB))
        status, _ = invoke("PUT", f"/matches/{KEY}/applied")
        self.assertEqual(status, 401)


if __name__ == "__main__":
    unittest.main()


class Criterion2RepeatIsOneAtomicWrite(AppliedTestCase):
    """A repeat PUT is a single UpdateItem, so it has no read to race with a DELETE."""

    def test_put_is_one_update_with_if_not_exists_and_no_read(self):
        calls = []
        real_update = self.table.update_item
        self.table.update_item = lambda **kw: (calls.append(("update", kw)), real_update(**kw))[1]
        self.table.get_item = lambda **kw: self.fail("PUT must not read the item back")
        invoke("PUT", f"/matches/{KEY}/applied", sub=SUB)
        self.clock_value = LATER
        status, payload = invoke("PUT", f"/matches/{KEY}/applied", sub=SUB)
        self.assertEqual((status, payload), (200, {"appliedAt": FIRST}))
        self.assertEqual(len(calls), 2)
        for _, kw in calls:
            self.assertEqual(kw["UpdateExpression"], "SET appliedAt = if_not_exists(appliedAt, :now)")
            self.assertEqual(kw["ConditionExpression"], "attribute_exists(PK)")
            self.assertEqual(kw["ReturnValues"], "ALL_NEW")
            self.assertEqual(set(kw["Key"]), {"PK", "SK"})

    def test_a_delete_between_two_puts_is_not_a_404_for_the_first(self):
        # The old flow (failed condition, then GetItem) returned 404 here if the DELETE landed between.
        invoke("PUT", f"/matches/{KEY}/applied", sub=SUB)
        real_update = self.table.update_item

        def update_then_clear(**kw):
            result = real_update(**kw)
            self.table.update_item = real_update
            self.table.delete_item(Key=froop_keys.match(SUB, KEY))
            return result

        self.table.update_item = update_then_clear
        status, payload = invoke("PUT", f"/matches/{KEY}/applied", sub=SUB)
        self.assertEqual((status, payload), (200, {"appliedAt": FIRST}))
