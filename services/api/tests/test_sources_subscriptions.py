"""WEB-T07: one test class per acceptance criterion.

DynamoDB is moto's, built from the shared table definition (`froop_keys.testing`).
"""
import os
import unittest
from unittest.mock import patch

import boto3
import froop_keys
from froop_keys.testing import create_table
from moto import mock_aws

from froop_api.deps import get_source_store
from froop_api.sources import SourceStore
from handler import app
from tests.helpers import OTHER_SUB, SUB, invoke

FEED = "jobicy.engineering"
NOW = "2026-12-06T12:00:00Z"
META = {
    **froop_keys.source_meta(FEED), "itemType": "Source", "provider": "jobicy", "visibility": "catalog",
    "displayName": "Jobicy engineering", "enabled": True,
}


class SourcesTestCase(unittest.TestCase):
    def setUp(self):
        env = {"AWS_DEFAULT_REGION": "us-east-1", "AWS_ACCESS_KEY_ID": "testing", "AWS_SECRET_ACCESS_KEY": "testing"}
        self.enterContext(patch.dict(os.environ, env))
        self.enterContext(mock_aws())
        name = create_table(boto3.client("dynamodb"))
        self.table = boto3.resource("dynamodb").Table(name)
        self.table.put_item(Item={**META, "lastSuccessAt": 1796558400, "lastErrorCode": "feed_timeout"})
        # What the worker keeps in the feed's other items, which the API must never read.
        self.table.put_item(Item={**froop_keys.discovery_checkpoint(), "itemType": "DiscoveryCheckpoint",
                                  "leaseOwner": "secret-lease", "cursor": "secret-cursor"})
        self.store = SourceStore(self.table, clock=lambda: NOW)
        # moto accepts extra attributes in Key; real DynamoDB rejects them. Record what is sent.
        self.keyed = []
        self.table.meta.client.meta.events.register(
            "provide-client-params.dynamodb.*", lambda params, model, **kw: self.keyed.append(
                (model.name, params.get("Key"))))
        self.enterContext(patch.dict(app.dependency_overrides, {get_source_store: lambda: self.store}))

    def item(self, sub, source_id=FEED):
        return self.table.get_item(Key=froop_keys.subscription(sub, source_id), ConsistentRead=True).get("Item")

    def count(self):
        return self.table.scan(ConsistentRead=True)["Count"]


class Criterion1ListTheFeed(SourcesTestCase):
    def test_returns_the_one_feed_and_an_empty_private_list(self):
        status, payload = invoke("GET", "/sources", sub=SUB)
        self.assertEqual(status, 200)
        self.assertEqual(payload["private"], [])
        self.assertEqual(payload["catalog"], [{
            "sourceId": FEED, "displayName": "Jobicy engineering", "provider": "jobicy",
            "visibility": "catalog", "subscribed": False,
            "lastSuccessAt": "2026-12-06T12:00:00Z", "lastErrorCode": "feed_timeout",
        }])

    def test_the_feed_is_marked_subscribed_for_a_subscriber(self):
        invoke("POST", f"/subscriptions/{FEED}", sub=SUB)
        _, payload = invoke("GET", "/sources", sub=SUB)
        self.assertTrue(payload["catalog"][0]["subscribed"])

    def test_health_is_null_before_the_first_poll(self):
        self.table.update_item(Key=froop_keys.source_meta(FEED),
                               UpdateExpression="REMOVE lastSuccessAt, lastErrorCode")
        _, payload = invoke("GET", "/sources", sub=SUB)
        self.assertIsNone(payload["catalog"][0]["lastSuccessAt"])
        self.assertIsNone(payload["catalog"][0]["lastErrorCode"])

    def test_the_feed_is_listed_before_the_worker_creates_its_record(self):
        self.table.delete_item(Key=froop_keys.source_meta(FEED))
        status, payload = invoke("GET", "/sources", sub=SUB)
        self.assertEqual(status, 200)
        self.assertEqual(payload["catalog"][0]["sourceId"], FEED)
        self.assertEqual(payload["catalog"][0]["displayName"], "Jobicy engineering")


class Criterion2ReadsTheSourceRecordOnly(SourcesTestCase):
    def test_only_the_source_meta_and_the_callers_subscription_are_read(self):
        reads = []
        real_get = self.table.get_item
        self.table.get_item = lambda **kw: (reads.append(kw["Key"]), real_get(**kw))[1]
        self.table.query = self.table.scan = lambda **kw: self.fail("GET /sources must read by key only")
        status, payload = invoke("GET", "/sources", sub=SUB)
        self.assertEqual(status, 200)
        pk = lambda key: {"PK": key["PK"], "SK": key["SK"]}
        self.assertEqual(reads, [pk(froop_keys.source_meta(FEED)), pk(froop_keys.subscription(SUB, FEED))])

    def test_the_response_has_no_checkpoint_fields(self):
        _, payload = invoke("GET", "/sources", sub=SUB)
        text = str(payload)
        self.assertNotIn("secret-lease", text)
        self.assertNotIn("secret-cursor", text)
        self.assertEqual(set(payload["catalog"][0]), {
            "sourceId", "displayName", "provider", "visibility", "subscribed", "lastSuccessAt", "lastErrorCode"})


class Criterion3Subscribe(SourcesTestCase):
    def test_subscribing_writes_the_subscription_item_and_returns_201(self):
        before = self.count()
        status, payload = invoke("POST", f"/subscriptions/{FEED}", sub=SUB)
        self.assertEqual((status, payload), (201, None))
        self.assertEqual(self.count(), before + 1)
        self.assertEqual(self.item(SUB), {
            **froop_keys.subscription(SUB, FEED), "itemType": "Subscription", "sourceId": FEED, "createdAt": NOW,
        })

    def test_a_second_request_is_409_and_writes_nothing(self):
        invoke("POST", f"/subscriptions/{FEED}", sub=SUB)
        stored = self.item(SUB)
        before = self.count()
        self.store.clock = lambda: "2027-01-01T00:00:00Z"
        status, payload = invoke("POST", f"/subscriptions/{FEED}", sub=SUB)
        self.assertEqual(status, 409)
        self.assertEqual(payload["error"]["code"], "already_subscribed")
        self.assertEqual(self.count(), before)
        self.assertEqual(self.item(SUB), stored)

    def test_the_api_writes_no_work_items(self):
        # The worker creates the backlog (Graham Cohick, JDM-I01 amendment A, 2026-12-05).
        invoke("POST", f"/subscriptions/{FEED}", sub=SUB)
        keys = [i["SK"] for i in self.table.scan()["Items"] if i["PK"] == f"USER#{SUB}"]
        self.assertEqual(keys, [f"SUB#{FEED}"])


class Criterion4Unsubscribe(SourcesTestCase):
    def test_unsubscribing_removes_the_item_and_returns_204(self):
        invoke("POST", f"/subscriptions/{FEED}", sub=SUB)
        status, payload = invoke("DELETE", f"/subscriptions/{FEED}", sub=SUB)
        self.assertEqual((status, payload), (204, None))
        self.assertIsNone(self.item(SUB))

    def test_it_is_204_when_the_caller_was_not_subscribed(self):
        status, _ = invoke("DELETE", f"/subscriptions/{FEED}", sub=SUB)
        self.assertEqual(status, 204)

    def test_it_leaves_historical_matches_alone(self):
        match = {**froop_keys.match(SUB, "jobicy.1"), "itemType": "Match", "postingKey": "jobicy.1"}
        self.table.put_item(Item=match)
        invoke("POST", f"/subscriptions/{FEED}", sub=SUB)
        invoke("DELETE", f"/subscriptions/{FEED}", sub=SUB)
        self.assertEqual(self.table.get_item(Key=froop_keys.match(SUB, "jobicy.1"))["Item"], match)


class Criterion5OtherSourceIds(SourcesTestCase):
    def test_any_other_source_id_is_404_and_writes_nothing(self):
        before = self.count()
        for source_id in ["gh.acme.123", "jobicy.other", "JOBICY.ENGINEERING", "x", f"{FEED}.extra", "%2e%2e"]:
            for method in ("POST", "DELETE"):
                with self.subTest(method=method, sourceId=source_id):
                    status, payload = invoke(method, f"/subscriptions/{source_id}", sub=SUB)
                    self.assertEqual(status, 404)
                    self.assertEqual(payload["error"]["code"], "not_found")
        self.assertEqual(self.count(), before)

    def test_a_delete_with_another_id_does_not_remove_the_feed_subscription(self):
        invoke("POST", f"/subscriptions/{FEED}", sub=SUB)
        invoke("DELETE", "/subscriptions/jobicy.other", sub=SUB)
        self.assertIsNotNone(self.item(SUB))


class Criterion6RemovedRoutes(SourcesTestCase):
    def test_source_management_routes_are_404(self):
        for method, path in [("POST", "/sources"), ("DELETE", f"/sources/{FEED}"), ("POST", f"/sources/{FEED}/refresh")]:
            with self.subTest(route=f"{method} {path}"):
                status, payload = invoke(method, path, sub=SUB, body={"board": "acme"} if method == "POST" else None)
                self.assertEqual(status, 404)
                self.assertEqual(payload["error"]["code"], "not_found")
        self.assertEqual(self.count(), 2)


class Criterion7OneStudentAtATime(SourcesTestCase):
    def test_subscribing_does_not_change_another_students_state(self):
        invoke("POST", f"/subscriptions/{FEED}", sub=SUB)
        self.assertIsNone(self.item(OTHER_SUB))
        _, payload = invoke("GET", "/sources", sub=OTHER_SUB)
        self.assertFalse(payload["catalog"][0]["subscribed"])

    def test_unsubscribing_leaves_another_students_subscription(self):
        invoke("POST", f"/subscriptions/{FEED}", sub=SUB)
        invoke("POST", f"/subscriptions/{FEED}", sub=OTHER_SUB)
        invoke("DELETE", f"/subscriptions/{FEED}", sub=SUB)
        self.assertIsNone(self.item(SUB))
        self.assertIsNotNone(self.item(OTHER_SUB))

    def test_a_sub_in_the_query_is_ignored(self):
        invoke("POST", f"/subscriptions/{FEED}", sub=SUB, query=f"sub={OTHER_SUB}")
        self.assertIsNotNone(self.item(SUB))
        self.assertIsNone(self.item(OTHER_SUB))

    def test_an_unsigned_request_changes_nothing(self):
        status, _ = invoke("POST", f"/subscriptions/{FEED}")
        self.assertEqual(status, 401)
        self.assertEqual(self.count(), 2)


if __name__ == "__main__":
    unittest.main()


class KeyShape(SourcesTestCase):
    """GetItem and DeleteItem Keys carry exactly PK and SK; PutItem keeps the index attributes."""

    def test_get_and_delete_send_only_the_primary_key(self):
        invoke("POST", f"/subscriptions/{FEED}", sub=SUB)
        invoke("GET", "/sources", sub=SUB)
        invoke("DELETE", f"/subscriptions/{FEED}", sub=SUB)
        keyed = [(name, key) for name, key in self.keyed if key is not None]
        self.assertTrue({"GetItem", "DeleteItem"} <= {name for name, _ in keyed})
        for name, key in keyed:
            self.assertEqual({"PK", "SK"}, set(key), name)

    def test_put_keeps_the_index_attributes(self):
        invoke("POST", f"/subscriptions/{FEED}", sub=SUB)
        stored = self.item(SUB)
        self.assertEqual(froop_keys.subscription(SUB, FEED)["GSI1PK"], stored["GSI1PK"])
        self.assertEqual(froop_keys.subscription(SUB, FEED)["GSI1SK"], stored["GSI1SK"])
