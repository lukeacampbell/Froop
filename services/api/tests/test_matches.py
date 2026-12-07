"""WEB-T08: one test class per acceptance criterion.

DynamoDB and S3 are moto's. The table is built from the shared definition
(`froop_keys.testing`), so the feed really goes through GSI3 and its projection. The signing
key is a throwaway RSA key held by a fake Secrets Manager, and every signed link is checked
against its public half.
"""
import base64
import json
import os
import unittest
from datetime import datetime, timezone
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

import boto3
import froop_keys
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa
from froop_keys.testing import create_table, table_definition
from moto import mock_aws

from froop_api import deps
from froop_api.deps import get_match_store
from froop_api.matches import MatchStore, decode_cursor, encode_cursor
from froop_api.signing import ResumeLinkSigner, SigningUnavailable
from handler import app
from tests.helpers import OTHER_SUB, SUB, invoke

BUCKET = "froop-test-resumes"
BASE_URL = "https://d111111abcdef8.cloudfront.net"
KEY_PAIR_ID = "KTESTKEYPAIR"
SECRET_ARN = "arn:aws:secretsmanager:us-east-1:000000000000:secret:signing-key"
ISSUED = datetime(2026, 12, 6, 12, 0, 0, tzinfo=timezone.utc)
PRIVATE_KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
PEM = PRIVATE_KEY.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                serialization.NoEncryption()).decode()


class FakeSecrets:
    def __init__(self, value=PEM):
        self.value, self.reads = value, 0

    def get_secret_value(self, SecretId):
        self.reads += 1
        if self.value is None:
            raise RuntimeError("ResourceNotFoundException")
        return {"SecretString": self.value}


def created_at(n):
    """The n-th second of 2026-12-05, as the Matcher writes `createdAt` (millisecond precision)."""
    return f"2026-12-05T10:{n // 60:02d}:{n % 60:02d}.000Z"


def match_item(sub, posting_key, n=0, **extra):
    when = extra.pop("createdAt", created_at(n))
    return {
        **froop_keys.match(sub, posting_key), **froop_keys.match_feed_gsi3(sub, when, posting_key),
        "itemType": "Match", "postingKey": posting_key, "createdAt": when,
        "postingSnapshot": {"title": f"Title {posting_key}", "company": f"Company {posting_key}",
                            "location": "Remote", "applyUrl": f"https://example.com/{posting_key}",
                            "description": f"Description of {posting_key}", "attribution": "Jobicy"},
        "renderStatus": "pending", "notifyStatus": "pending", "generation": 1, **extra,
    }


def verify_link(test, url, sub, expected_key, issued=ISSUED):
    """Check a CloudFront canned-policy link: path, expiry, key pair, and RSA-SHA1 signature."""
    parts = urlsplit(url)
    query = parse_qs(parts.query)
    test.assertEqual(f"{parts.scheme}://{parts.netloc}", BASE_URL)
    test.assertEqual(parts.path.lstrip("/"), expected_key)
    test.assertTrue(parts.path.startswith(f"/resume/{sub}/"))
    test.assertEqual(query["Key-Pair-Id"], [KEY_PAIR_ID])
    expires = int(query["Expires"][0])
    test.assertEqual(expires, int(issued.timestamp()) + 15 * 60)
    policy = ('{"Statement":[{"Resource":"%s","Condition":{"DateLessThan":{"AWS:EpochTime":%d}}}]}'
              % (f"{BASE_URL}/{expected_key}", expires))
    signature = base64.b64decode(query["Signature"][0].replace("-", "+").replace("_", "=").replace("~", "/"))
    PRIVATE_KEY.public_key().verify(signature, policy.encode(), padding.PKCS1v15(), hashes.SHA1())
    return expires


class MatchesTestCase(unittest.TestCase):
    def setUp(self):
        env = {"AWS_DEFAULT_REGION": "us-east-1", "AWS_ACCESS_KEY_ID": "testing", "AWS_SECRET_ACCESS_KEY": "testing"}
        self.enterContext(patch.dict(os.environ, env))
        self.enterContext(mock_aws())
        name = self.make_table(boto3.client("dynamodb"))
        self.table = boto3.resource("dynamodb").Table(name)
        self.s3 = boto3.client("s3")
        self.s3.create_bucket(Bucket=BUCKET)
        self.secrets = FakeSecrets()
        self.signer = ResumeLinkSigner(self.secrets, SECRET_ARN, KEY_PAIR_ID, BASE_URL, 900, clock=lambda: ISSUED)
        self.store = MatchStore(self.table, self.s3, BUCKET, self.signer)
        self.enterContext(patch.dict(app.dependency_overrides, {get_match_store: lambda: self.store}))

    def make_table(self, client):
        return create_table(client)

    def add(self, sub, posting_key, n=0, **extra):
        self.table.put_item(Item=match_item(sub, posting_key, n, **extra))

    def add_pdf(self, sub, posting_key, generation, body=b"%PDF-1.4 test"):
        key = f"resume/{sub}/{posting_key}/g{generation}.pdf"
        self.s3.put_object(Bucket=BUCKET, Key=key, Body=body)
        return key

    def feed(self, query=""):
        return invoke("GET", "/matches", sub=SUB, query=query)

    def keys_of(self, payload):
        return [item["postingKey"] for item in payload["items"]]


class Criterion1FeedOrderAndSize(MatchesTestCase):
    def test_returns_the_callers_matches_newest_first(self):
        for n, key in enumerate(["jobicy.1", "jobicy.2", "jobicy.3"]):
            self.add(SUB, key, n)
        self.add(OTHER_SUB, "jobicy.9", 10)
        status, payload = self.feed()
        self.assertEqual(status, 200)
        self.assertEqual(self.keys_of(payload), ["jobicy.3", "jobicy.2", "jobicy.1"])

    def test_each_item_has_the_feed_fields(self):
        self.add(SUB, "jobicy.1", 5, appliedAt="2026-12-06T09:00:00Z", renderStatus="rendered")
        self.add(SUB, "jobicy.2", 6)
        _, payload = self.feed()
        newest, older = payload["items"]
        self.assertEqual(older, {
            "postingKey": "jobicy.1", "title": "Title jobicy.1", "company": "Company jobicy.1",
            "location": "Remote", "createdAt": created_at(5), "appliedAt": "2026-12-06T09:00:00Z",
            "renderStatus": "rendered",
        })
        self.assertIsNone(newest["appliedAt"])
        self.assertEqual(newest["renderStatus"], "pending")

    def test_the_default_page_is_25(self):
        for n in range(30):
            self.add(SUB, f"jobicy.{n + 1}", n)
        _, payload = self.feed()
        self.assertEqual(len(payload["items"]), 25)
        self.assertEqual(payload["items"][0]["postingKey"], "jobicy.30")

    def test_a_limit_from_1_to_100_is_used(self):
        for n in range(12):
            self.add(SUB, f"jobicy.{n + 1}", n)
        for limit in (1, 5, 100):
            with self.subTest(limit=limit):
                _, payload = self.feed(f"limit={limit}")
                self.assertEqual(len(payload["items"]), min(limit, 12))

    def test_a_limit_outside_1_to_100_is_400(self):
        self.add(SUB, "jobicy.1")
        for limit in ("0", "101", "-1", "abc", "1.5", ""):
            with self.subTest(limit=limit):
                status, payload = self.feed(f"limit={limit}")
                self.assertEqual(status, 400)
                self.assertIn("code", payload["error"])

    def test_without_the_projection_the_posting_fields_are_read_with_one_batch_read_per_page(self):
        # DB-Q11 before the GSI3 projection is deployed (and for matches created before the Matcher
        # copies the fields): `read_display_fields` makes one BatchGetItem per page.
        for n in range(4):
            self.add(SUB, f"jobicy.{n + 1}", n)
        client = self.table.meta.client
        with patch.object(client, "batch_get_item", wraps=client.batch_get_item) as batch:
            _, payload = self.feed("limit=3")
        self.assertEqual(batch.call_count, 1)
        self.assertEqual([i["title"] for i in payload["items"]], ["Title jobicy.4", "Title jobicy.3", "Title jobicy.2"])

    def test_a_page_cut_short_by_dynamodb_still_gets_a_cursor_and_loses_nothing(self):
        # DynamoDB ends a Query at 1 MiB, with a LastEvaluatedKey, before `Limit` items. Emulate it.
        keys = [f"jobicy.{n + 1}" for n in range(5)]
        for n, key in enumerate(keys):
            self.add(SUB, key, n)
        real = self.table.query
        with patch.object(self.table, "query", side_effect=lambda **kw: real(**{**kw, "Limit": min(kw["Limit"], 2)})) as query:
            _, first = self.feed("limit=3")
            self.assertEqual(self.keys_of(first), ["jobicy.5", "jobicy.4", "jobicy.3"])
            self.assertIn("nextCursor", first)
            _, second = self.feed(f"limit=3&cursor={first['nextCursor']}")
            self.assertEqual(self.keys_of(second), ["jobicy.2", "jobicy.1"])
            self.assertNotIn("nextCursor", second)
            self.assertGreater(query.call_count, 2)

    def test_a_cut_short_page_that_ends_the_partition_has_no_cursor(self):
        for n in range(3):
            self.add(SUB, f"jobicy.{n + 1}", n)
        real = self.table.query
        with patch.object(self.table, "query", side_effect=lambda **kw: real(**{**kw, "Limit": min(kw["Limit"], 1)})):
            _, payload = self.feed("limit=3")
        self.assertEqual(len(payload["items"]), 3)
        self.assertNotIn("nextCursor", payload)

    def test_a_truncated_page_with_a_last_evaluated_key_and_few_items_returns_a_cursor(self):
        # The page the reviewer described: fewer than `limit` items and a LastEvaluatedKey.
        for n in range(4):
            self.add(SUB, f"jobicy.{n + 1}", n)
        real = self.table.query
        calls = []

        def one_item_then_stop(**kw):
            calls.append(kw)
            return real(**{**kw, "Limit": 1})

        with patch.object(self.table, "query", side_effect=one_item_then_stop):
            _, payload = self.feed("limit=2")
        self.assertEqual(self.keys_of(payload), ["jobicy.4", "jobicy.3"])
        self.assertIn("nextCursor", payload)

    def test_an_empty_feed_is_an_empty_page(self):
        status, payload = self.feed()
        self.assertEqual((status, payload), (200, {"items": []}))


class BatchReadThrottling(MatchesTestCase):
    """The BatchGetItem fallback retries UnprocessedKeys a bounded number of times, with backoff."""

    def setUp(self):
        super().setUp()
        self.sleeps = []
        self.store = MatchStore(self.table, self.s3, BUCKET, self.signer, sleep=self.sleeps.append)
        self.enterContext(patch.dict(app.dependency_overrides, {get_match_store: lambda: self.store}))
        for n in range(2):
            self.add(SUB, f"jobicy.{n + 1}", n)

    def throttle(self, client, times):
        real, state = client.batch_get_item, {"n": 0}

        def batch(**kw):
            state["n"] += 1
            if state["n"] <= times:
                return {"Responses": {}, "UnprocessedKeys": kw["RequestItems"]}
            return real(**kw)

        return patch.object(client, "batch_get_item", side_effect=batch), state

    def test_transient_throttling_is_retried_with_growing_delays_and_succeeds(self):
        patcher, state = self.throttle(self.table.meta.client, 3)
        with patcher:
            status, payload = self.feed()
        self.assertEqual(status, 200)
        self.assertEqual([i["title"] for i in payload["items"]], ["Title jobicy.2", "Title jobicy.1"])
        self.assertEqual(state["n"], 4)
        self.assertEqual(self.sleeps, [0.05, 0.1, 0.2])

    def test_sustained_throttling_stops_and_answers_500_internal_error(self):
        patcher, state = self.throttle(self.table.meta.client, 10**6)
        with patcher:
            status, payload = self.feed()
        self.assertEqual(status, 500)
        self.assertEqual(payload["error"]["code"], "internal_error")
        self.assertEqual(state["n"], 5)
        self.assertEqual(self.sleeps, [0.05, 0.1, 0.2, 0.4])


def create_table_with_projected_display_fields(client, name="froop-test"):
    """The table as DB-T01 PR #63 defines it: GSI3 also projects `title`, `company`, and `location`.

    Built from the shared definition with the three attributes added when they aren't there yet,
    so it is the same table before and after #63 merges."""
    definition = table_definition()
    gsi3 = next(g for g in definition["table"]["GlobalSecondaryIndexes"] if g["IndexName"] == "GSI3")
    attributes = gsi3["Projection"]["NonKeyAttributes"]
    attributes += [f for f in ("title", "company", "location") if f not in attributes]
    client.create_table(TableName=name, **definition["table"])
    return name


class Criterion1WithTheProjectedDisplayFields(MatchesTestCase):
    """DB-Q11 option 1, accepted 2026-12-06: the feed reads the fields GSI3 projects, with no second read."""

    def make_table(self, client):
        return create_table_with_projected_display_fields(client)

    def projected(self, posting_key, n, **extra):
        # What the Matcher writes at match creation (JDM-T07): top-level copies of the snapshot's strings.
        self.add(SUB, posting_key, n, title=f"Projected {posting_key}", company="Projected Co",
                 location="Projected place", **extra)

    def test_a_page_whose_matches_carry_the_fields_makes_no_second_read(self):
        for n in range(3):
            self.projected(f"jobicy.{n + 1}", n)
        client = self.table.meta.client
        with patch.object(client, "batch_get_item", wraps=client.batch_get_item) as batch:
            status, payload = self.feed()
        self.assertEqual(status, 200)
        batch.assert_not_called()
        self.assertEqual(payload["items"][0]["title"], "Projected jobicy.3")
        self.assertEqual((payload["items"][0]["company"], payload["items"][0]["location"]),
                         ("Projected Co", "Projected place"))
        self.assertEqual(set(payload["items"][0]), {"postingKey", "title", "company", "location",
                                                    "createdAt", "appliedAt", "renderStatus"})

    def test_a_match_without_the_fields_is_read_from_its_snapshot_and_only_that_one(self):
        self.add(SUB, "jobicy.1", 1)  # created before the Matcher copied the fields
        self.projected("jobicy.2", 2)
        client = self.table.meta.client
        with patch.object(client, "batch_get_item", wraps=client.batch_get_item) as batch:
            _, payload = self.feed()
        self.assertEqual(batch.call_count, 1)
        requested = batch.call_args.kwargs["RequestItems"][self.table.name]["Keys"]
        self.assertEqual(requested, [froop_keys.match(SUB, "jobicy.1")])
        self.assertEqual([(i["postingKey"], i["title"]) for i in payload["items"]],
                         [("jobicy.2", "Projected jobicy.2"), ("jobicy.1", "Title jobicy.1")])

    def test_a_cursor_walk_over_a_mixed_feed_returns_every_match_once(self):
        for n in range(6):
            if n % 2:
                self.projected(f"jobicy.{n + 1}", n)
            else:
                self.add(SUB, f"jobicy.{n + 1}", n)
        seen, query = [], "limit=2"
        while True:
            _, payload = self.feed(query)
            seen += self.keys_of(payload)
            if "nextCursor" not in payload:
                break
            query = f"limit=2&cursor={payload['nextCursor']}"
        self.assertEqual(seen, [f"jobicy.{n}" for n in range(6, 0, -1)])


class Criterion2Cursor(MatchesTestCase):
    def walk(self, limit, sub=SUB):
        seen, pages, query = [], [], f"limit={limit}"
        while True:
            _, payload = invoke("GET", "/matches", sub=sub, query=query)
            pages.append(payload)
            seen += self.keys_of(payload)
            if "nextCursor" not in payload:
                return seen, pages
            query = f"limit={limit}&cursor={payload['nextCursor']}"

    def test_following_the_cursor_returns_every_match_exactly_once(self):
        keys = [f"jobicy.{n + 1}" for n in range(7)]
        for n, key in enumerate(keys):
            self.add(SUB, key, n)
        seen, pages = self.walk(3)
        self.assertEqual(seen, list(reversed(keys)))
        self.assertEqual([len(p["items"]) for p in pages], [3, 3, 1])

    def test_the_last_page_has_no_cursor_even_when_it_is_exactly_full(self):
        for n in range(6):
            self.add(SUB, f"jobicy.{n + 1}", n)
        seen, pages = self.walk(3)
        self.assertEqual(len(seen), 6)
        self.assertEqual(len(pages), 2)
        self.assertNotIn("nextCursor", pages[-1])
        self.assertIn("nextCursor", pages[0])

    def test_a_single_page_has_no_cursor(self):
        self.add(SUB, "jobicy.1")
        _, payload = self.feed()
        self.assertNotIn("nextCursor", payload)

    def test_matches_created_at_the_same_instant_are_each_returned_once(self):
        for key in ["jobicy.1", "jobicy.2", "jobicy.3", "jobicy.4", "jobicy.5"]:
            self.add(SUB, key, createdAt="2026-12-05T10:00:00.000Z")
        seen, _ = self.walk(2)
        self.assertEqual(sorted(seen), ["jobicy.1", "jobicy.2", "jobicy.3", "jobicy.4", "jobicy.5"])
        self.assertEqual(len(seen), len(set(seen)))

    def test_a_malformed_cursor_is_400(self):
        self.add(SUB, "jobicy.1")
        not_json = base64.urlsafe_b64encode(b"hello").decode()
        wrong_keys = base64.urlsafe_b64encode(json.dumps({"PK": f"USER#{SUB}"}).encode()).decode()
        a_list = base64.urlsafe_b64encode(b"[1, 2]").decode()
        for cursor in ["not a cursor!", not_json, wrong_keys, a_list, "%00", "e30"]:
            with self.subTest(cursor=cursor):
                status, payload = self.feed(f"cursor={cursor}")
                self.assertEqual(status, 400)
                self.assertEqual(payload["error"]["code"], "invalid_cursor")

    def test_a_cursor_issued_to_another_student_is_400(self):
        for n in range(3):
            self.add(OTHER_SUB, f"jobicy.{n + 1}", n)
        _, theirs = invoke("GET", "/matches", sub=OTHER_SUB, query="limit=1")
        self.add(SUB, "jobicy.7")
        status, payload = self.feed(f"cursor={theirs['nextCursor']}")
        self.assertEqual(status, 400)
        self.assertEqual(payload["error"]["code"], "invalid_cursor")

    def test_a_forged_cursor_that_mixes_in_another_students_key_is_400(self):
        position = {**froop_keys.match(OTHER_SUB, "jobicy.1"),
                    **froop_keys.match_feed_gsi3(SUB, created_at(1), "jobicy.1")}
        forged = encode_cursor(position)
        status, _ = self.feed(f"cursor={forged}")
        self.assertEqual(status, 400)
        # And the other way round: another student's GSI3 partition with the caller's base key.
        position = {**froop_keys.match(SUB, "jobicy.1"),
                    **froop_keys.match_feed_gsi3(OTHER_SUB, created_at(1), "jobicy.1")}
        status, _ = self.feed(f"cursor={encode_cursor(position)}")
        self.assertEqual(status, 400)

    def test_a_cursor_that_does_not_match_its_own_keys_is_refused(self):
        position = {**froop_keys.match(SUB, "jobicy.1"), **froop_keys.match_feed_gsi3(SUB, created_at(1), "jobicy.2")}
        with self.assertRaises(Exception):
            decode_cursor(encode_cursor(position), SUB)


class Criterion3OneMatch(MatchesTestCase):
    def test_returns_the_posting_copy_delivery_state_and_applied_at(self):
        self.add(SUB, "jobicy.1", 5, appliedAt="2026-12-06T09:00:00Z", renderStatus="failed",
                 renderReason="template_error", notifyStatus="sent")
        status, payload = invoke("GET", "/matches/jobicy.1", sub=SUB)
        self.assertEqual(status, 200)
        self.assertEqual(payload, {
            "postingKey": "jobicy.1",
            "posting": {"title": "Title jobicy.1", "company": "Company jobicy.1", "location": "Remote",
                        "applyUrl": "https://example.com/jobicy.1", "description": "Description of jobicy.1",
                        "attribution": "Jobicy"},
            "createdAt": created_at(5), "appliedAt": "2026-12-06T09:00:00Z",
            "renderStatus": "failed", "renderReason": "template_error", "notifyStatus": "sent",
            "resume": None, "earlierResumes": [], "regenerating": False,
        })

    def test_the_posting_is_the_matchs_own_copy_not_the_live_posting(self):
        self.add(SUB, "jobicy.1")
        self.table.put_item(Item={**froop_keys.posting("jobicy.1"), "itemType": "Posting", "title": "Changed later"})
        _, payload = invoke("GET", "/matches/jobicy.1", sub=SUB)
        self.assertEqual(payload["posting"]["title"], "Title jobicy.1")

    def test_attribution_is_the_copys_own(self):
        # WEB-T17 criterion 1: passed through from the match's own postingSnapshot.
        snapshot = {**match_item(SUB, "jobicy.1")["postingSnapshot"], "attribution": "Jobicy feed"}
        self.add(SUB, "jobicy.1", postingSnapshot=snapshot)
        _, payload = invoke("GET", "/matches/jobicy.1", sub=SUB)
        self.assertEqual(payload["posting"]["attribution"], "Jobicy feed")

    def test_attribution_is_empty_when_the_copy_has_none(self):
        # WEB-T17 criterion 1: a copy written without attribution answers an empty string.
        snapshot = match_item(SUB, "jobicy.1")["postingSnapshot"]
        del snapshot["attribution"]
        self.add(SUB, "jobicy.1", postingSnapshot=snapshot)
        _, payload = invoke("GET", "/matches/jobicy.1", sub=SUB)
        self.assertEqual(payload["posting"]["attribution"], "")

    def test_a_match_that_does_not_exist_is_404(self):
        status, payload = invoke("GET", "/matches/jobicy.404", sub=SUB)
        self.assertEqual(status, 404)
        self.assertEqual(payload["error"]["code"], "not_found")

    def test_another_students_match_is_404(self):
        self.add(OTHER_SUB, "jobicy.1")
        status, payload = invoke("GET", "/matches/jobicy.1", sub=SUB)
        self.assertEqual(status, 404)
        self.assertNotIn("Title", json.dumps(payload))

    def test_a_posting_key_that_is_not_a_valid_key_is_404(self):
        for bad in ["a" * 201, "has space", "semi;colon"]:
            with self.subTest(key=bad):
                status, _ = invoke("GET", f"/matches/{bad}", sub=SUB)
                self.assertEqual(status, 404)


class Criterion4CurrentResume(MatchesTestCase):
    def test_a_rendered_match_has_a_working_signed_link_that_expires_in_15_minutes(self):
        key = self.add_pdf(SUB, "jobicy.1", 2)
        self.add(SUB, "jobicy.1", renderStatus="rendered", pdfKey=key, generation=2)
        _, payload = invoke("GET", "/matches/jobicy.1", sub=SUB)
        resume = payload["resume"]
        self.assertEqual(resume["generation"], 2)
        expires = verify_link(self, resume["url"], SUB, key)
        self.assertEqual(resume["expiresAt"], "2026-12-06T12:15:00Z")
        self.assertEqual(expires, int(datetime(2026, 12, 6, 12, 15, tzinfo=timezone.utc).timestamp()))

    def test_every_other_status_has_no_link_and_gives_the_reason(self):
        for status_name, reason in [("pending", None), ("skipped", "bank_replaced"), ("failed", "template_error")]:
            with self.subTest(status=status_name):
                self.add(SUB, "jobicy.1", renderStatus=status_name, renderReason=reason,
                         **({"pdfKey": f"resume/{SUB}/jobicy.1/g1.pdf"} if status_name == "failed" else {}))
                status, payload = invoke("GET", "/matches/jobicy.1", sub=SUB)
                self.assertEqual(status, 200)
                self.assertIsNone(payload["resume"])
                self.assertEqual(payload["renderStatus"], status_name)
                self.assertEqual(payload["renderReason"], reason)
        # No link was wanted, so the signing key was never read.
        self.assertEqual(self.secrets.reads, 0)


class Criterion5EarlierResumes(MatchesTestCase):
    def test_lists_every_other_pdf_in_the_folder_each_with_its_own_link(self):
        keys = {g: self.add_pdf(SUB, "jobicy.1", g) for g in (1, 2, 3, 10)}
        self.add(SUB, "jobicy.1", renderStatus="rendered", pdfKey=keys[10], generation=10)
        _, payload = invoke("GET", "/matches/jobicy.1", sub=SUB)
        self.assertEqual(payload["resume"]["generation"], 10)
        earlier = payload["earlierResumes"]
        # Newest first, by number (g10 is newer than g3).
        self.assertEqual([r["generation"] for r in earlier], [3, 2, 1])
        for resume in earlier:
            verify_link(self, resume["url"], SUB, keys[resume["generation"]])
            self.assertEqual(resume["expiresAt"], "2026-12-06T12:15:00Z")
        self.assertEqual(len({r["url"] for r in earlier}), 3)

    def test_only_this_matchs_folder_is_listed(self):
        mine = self.add_pdf(SUB, "jobicy.1", 1)
        self.add_pdf(SUB, "jobicy.12", 1)  # a different match whose key starts the same way
        self.add_pdf(SUB, "jobicy.1", 2, body=b"x")
        self.add_pdf(OTHER_SUB, "jobicy.1", 1)  # another student's match with the same key
        self.s3.put_object(Bucket=BUCKET, Key=f"resume/{SUB}/jobicy.1/notes.txt", Body=b"not a resume")
        self.add(SUB, "jobicy.1", renderStatus="rendered", pdfKey=f"resume/{SUB}/jobicy.1/g2.pdf", generation=2)
        _, payload = invoke("GET", "/matches/jobicy.1", sub=SUB)
        self.assertEqual([r["generation"] for r in payload["earlierResumes"]], [1])
        verify_link(self, payload["earlierResumes"][0]["url"], SUB, mine)

    def test_when_there_is_no_current_resume_every_pdf_is_earlier(self):
        self.add_pdf(SUB, "jobicy.1", 1)
        self.add(SUB, "jobicy.1", renderStatus="pending", generation=2)
        _, payload = invoke("GET", "/matches/jobicy.1", sub=SUB)
        self.assertIsNone(payload["resume"])
        self.assertEqual([r["generation"] for r in payload["earlierResumes"]], [1])

    def test_a_match_with_one_resume_has_no_earlier_resumes(self):
        key = self.add_pdf(SUB, "jobicy.1", 1)
        self.add(SUB, "jobicy.1", renderStatus="rendered", pdfKey=key, generation=1)
        _, payload = invoke("GET", "/matches/jobicy.1", sub=SUB)
        self.assertEqual(payload["earlierResumes"], [])


class Criterion6SignedPaths(MatchesTestCase):
    def test_every_signed_path_starts_with_the_callers_folder(self):
        for sub in (SUB, OTHER_SUB):
            key = self.add_pdf(sub, "jobicy.1", 2)
            self.add_pdf(sub, "jobicy.1", 1)
            self.add(sub, "jobicy.1", renderStatus="rendered", pdfKey=key, generation=2)
            _, payload = invoke("GET", "/matches/jobicy.1", sub=sub)
            for resume in [payload["resume"], *payload["earlierResumes"]]:
                self.assertTrue(urlsplit(resume["url"]).path.startswith(f"/resume/{sub}/jobicy.1/"))

    def test_no_request_field_can_change_the_signed_path(self):
        key = self.add_pdf(SUB, "jobicy.1", 1)
        self.add(SUB, "jobicy.1", renderStatus="rendered", pdfKey=key, generation=1)
        other = self.add_pdf(OTHER_SUB, "jobicy.1", 1)
        for query in [f"sub={OTHER_SUB}", f"pdfKey={other}", f"key={other}", f"path=../{OTHER_SUB}"]:
            with self.subTest(query=query):
                _, payload = invoke("GET", "/matches/jobicy.1", sub=SUB, query=query,
                                    headers={"x-sub": OTHER_SUB})
                verify_link(self, payload["resume"]["url"], SUB, key)

    def test_a_stored_key_outside_the_matchs_folder_is_never_signed(self):
        foreign = self.add_pdf(OTHER_SUB, "jobicy.1", 1)
        self.add(SUB, "jobicy.1", renderStatus="rendered", pdfKey=foreign, generation=1)
        status, payload = invoke("GET", "/matches/jobicy.1", sub=SUB)
        self.assertEqual(status, 500)
        self.assertEqual(payload["error"]["code"], "internal_error")
        self.assertNotIn(OTHER_SUB, json.dumps(payload))
        self.assertEqual(self.secrets.reads, 0)

    def test_the_signer_refuses_a_path_outside_the_callers_folder(self):
        for bad in [f"resume/{OTHER_SUB}/jobicy.1/g1.pdf", f"resume/{SUB}/../{OTHER_SUB}/g1.pdf",
                    "uploads/x.tex", f"resume/{SUB}x/jobicy.1/g1.pdf"]:
            with self.subTest(key=bad):
                with self.assertRaises(ValueError):
                    self.signer.sign(SUB, bad)


class Criterion7SigningKey(MatchesTestCase):
    def rendered(self):
        key = self.add_pdf(SUB, "jobicy.1", 1)
        self.add(SUB, "jobicy.1", renderStatus="rendered", pdfKey=key, generation=1)

    def test_the_key_is_read_the_first_time_a_link_is_signed_and_kept(self):
        self.rendered()
        self.add_pdf(SUB, "jobicy.1", 0)
        self.assertEqual(self.secrets.reads, 0)
        invoke("GET", "/matches/jobicy.1", sub=SUB)
        self.assertEqual(self.secrets.reads, 1)  # two links signed, one read
        invoke("GET", "/matches/jobicy.1", sub=SUB)
        self.assertEqual(self.secrets.reads, 1)

    def test_a_missing_key_fails_that_request_and_is_not_cached(self):
        self.rendered()
        self.secrets.value = None
        status, payload = invoke("GET", "/matches/jobicy.1", sub=SUB)
        self.assertEqual(status, 500)
        self.assertEqual(payload, {"error": {"code": "internal_error", "message": "Something went wrong."}})
        self.assertEqual(self.secrets.reads, 1)
        status, _ = invoke("GET", "/matches/jobicy.1", sub=SUB)
        self.assertEqual((status, self.secrets.reads), (500, 2))  # it tried again
        self.secrets.value = PEM
        status, payload = invoke("GET", "/matches/jobicy.1", sub=SUB)
        self.assertEqual(status, 200)
        verify_link(self, payload["resume"]["url"], SUB, f"resume/{SUB}/jobicy.1/g1.pdf")

    def test_an_unreadable_key_is_also_not_cached(self):
        self.rendered()
        self.secrets.value = "not a pem"
        with self.assertRaises(SigningUnavailable):
            self.signer.sign(SUB, f"resume/{SUB}/jobicy.1/g1.pdf")
        self.secrets.value = PEM
        self.signer.sign(SUB, f"resume/{SUB}/jobicy.1/g1.pdf")
        self.assertEqual(self.secrets.reads, 2)

    def test_the_key_never_reaches_the_response_or_the_log(self):
        self.rendered()
        with self.assertLogs("froop.api", level="INFO") as logs:
            _, payload = invoke("GET", "/matches/jobicy.1", sub=SUB)
        self.assertNotIn("PRIVATE KEY", json.dumps(payload) + "\n".join(logs.output))

    def test_the_link_carries_the_key_pair_id_from_the_environment(self):
        env = {"TABLE_NAME": self.table.name, "RESUMES_BUCKET": BUCKET, "SIGNING_KEY_SECRET_ARN": SECRET_ARN,
               "CLOUDFRONT_KEY_PAIR_ID": "KFROMENV", "RESUME_BASE_URL": BASE_URL}
        with patch.dict(os.environ, env):
            deps.get_match_store.cache_clear()
            try:
                store = deps.get_match_store()
            finally:
                deps.get_match_store.cache_clear()
        self.assertEqual(store.signer._key_pair_id, "KFROMENV")
        self.assertEqual(store.bucket, BUCKET)
        self.assertEqual(store.signer._ttl, 900)


class Criterion8Regenerating(MatchesTestCase):
    def test_regenerating_is_true_while_a_request_is_active_and_false_otherwise(self):
        self.add(SUB, "jobicy.1")
        self.assertIs(invoke("GET", "/matches/jobicy.1", sub=SUB)[1]["regenerating"], False)
        self.add(SUB, "jobicy.1", activeRegenerationRequestId="3f2b8c1e-7a4d-4e6b-9c0d-1a2b3c4d5e6f",
                 activeRegenerationGeneration=2)
        self.assertIs(invoke("GET", "/matches/jobicy.1", sub=SUB)[1]["regenerating"], True)


class OneStudentAtATime(MatchesTestCase):
    def test_the_feed_never_includes_another_students_matches(self):
        self.add(OTHER_SUB, "jobicy.9", 3)
        self.add(SUB, "jobicy.1", 1)
        _, payload = self.feed()
        self.assertEqual(self.keys_of(payload), ["jobicy.1"])

    def test_unsigned_requests_are_401(self):
        self.assertEqual(invoke("GET", "/matches")[0], 401)
        self.assertEqual(invoke("GET", "/matches/jobicy.1")[0], 401)


if __name__ == "__main__":
    unittest.main()
