"""WEB-T05: one test class per acceptance criterion.

DynamoDB is moto's, built from the shared table definition (`froop_keys.testing`).
Cognito is a small fake: moto isn't needed for one call, and the fake lets a test
stage a second request arriving mid-creation.
"""
import os
import unittest
from unittest.mock import patch

import boto3
import froop_keys
from froop_keys.testing import create_table
from moto import mock_aws

from froop_api.deps import get_profile_store
from froop_api.profile import ProfileStore
from froop_api.settings import default_settings
from handler import app
from tests.helpers import OTHER_SUB, SUB, invoke

POOL = "us-east-1_TestPool"
DEFAULTS = {
    "deliveryMode": "daily",
    "titleIncludes": ["intern", "junior", "entry", "new grad", "graduate"],
    "titleExcludes": [],
    "locationIncludes": [],
}
VALID = {
    "deliveryMode": "instant",
    "titleIncludes": ["Software Engineer", "intern"],
    "titleExcludes": ["senior"],
    "locationIncludes": ["Remote"],
}


class FakeCognito:
    def __init__(self, users=None):
        self.users = users if users is not None else {
            SUB: ("student@example.edu", "true"),
            OTHER_SUB: ("other@example.edu", "true"),
        }
        self.calls = []
        self.before_answer = None

    def admin_get_user(self, UserPoolId, Username):
        self.calls.append((UserPoolId, Username))
        if self.before_answer:
            hook, self.before_answer = self.before_answer, None
            hook()
        email, verified = self.users[Username]
        return {"Username": Username, "UserAttributes": [
            {"Name": "sub", "Value": Username},
            {"Name": "email", "Value": email},
            {"Name": "email_verified", "Value": verified},
        ]}


class ProfileTestCase(unittest.TestCase):
    def setUp(self):
        env = {"AWS_DEFAULT_REGION": "us-east-1", "AWS_ACCESS_KEY_ID": "testing", "AWS_SECRET_ACCESS_KEY": "testing"}
        self.enterContext(patch.dict(os.environ, env))
        self.enterContext(mock_aws())
        name = create_table(boto3.client("dynamodb"))
        self.table = boto3.resource("dynamodb").Table(name)
        self.cognito = FakeCognito()
        self.store = ProfileStore(self.table, self.cognito, POOL, clock=lambda: "2026-12-03T12:00:00Z")
        self.enterContext(patch.dict(app.dependency_overrides, {get_profile_store: lambda: self.store}))

    def item(self, key):
        return self.table.get_item(Key=key, ConsistentRead=True).get("Item")

    def all_items(self):
        return self.table.scan(ConsistentRead=True)["Items"]


class Criterion1FirstGetCreatesBoth(ProfileTestCase):
    def test_first_get_returns_the_email_and_the_default_settings(self):
        status, payload = invoke("GET", "/me", sub=SUB)
        self.assertEqual(status, 200)
        self.assertEqual(payload, {"profile": {"email": "student@example.edu"}, "settings": DEFAULTS})

    def test_defaults_are_the_contracts(self):
        self.assertEqual(default_settings(), DEFAULTS)

    def test_it_stores_a_profile_item_as_db_i05_defines_it(self):
        invoke("GET", "/me", sub=SUB)
        self.assertEqual(self.item(froop_keys.profile(SUB)), {
            "PK": f"USER#{SUB}", "SK": "PROFILE", "itemType": "Profile", "sub": SUB,
            "email": "student@example.edu", "createdAt": "2026-12-03T12:00:00Z", "updatedAt": "2026-12-03T12:00:00Z",
        })

    def test_it_stores_a_settings_item_as_db_i05_defines_it(self):
        invoke("GET", "/me", sub=SUB)
        self.assertEqual(self.item(froop_keys.settings(SUB)), {
            "PK": f"USER#{SUB}", "SK": "SETTINGS", "itemType": "Settings", **DEFAULTS,
            "updatedAt": "2026-12-03T12:00:00Z",
        })

    def test_the_email_comes_from_cognito_by_the_callers_sub(self):
        invoke("GET", "/me", sub=SUB)
        self.assertEqual(self.cognito.calls, [(POOL, SUB)])

    def test_an_unverified_email_creates_nothing(self):
        self.cognito.users[SUB] = ("student@example.edu", "false")
        status, payload = invoke("GET", "/me", sub=SUB)
        self.assertEqual(status, 409)
        self.assertEqual(payload["error"]["code"], "email_not_verified")
        self.assertEqual(self.all_items(), [])


class Criterion2TwoFirstRequestsAtOnce(ProfileTestCase):
    def test_both_get_the_same_values_and_each_item_is_created_once(self):
        other_request = ProfileStore(self.table, FakeCognito(), POOL, clock=lambda: "2026-12-03T11:59:59Z")
        results = {}
        # A second first request finishes while this one is still asking Cognito for the email.
        self.cognito.before_answer = lambda: results.update(second=other_request.get_or_create(SUB))

        status, first = invoke("GET", "/me", sub=SUB)

        self.assertEqual(status, 200)
        self.assertEqual(first, results["second"])
        items = self.all_items()
        self.assertEqual(sorted(i["SK"] for i in items), ["PROFILE", "SETTINGS"])
        # What's stored is what the request that got there first wrote.
        self.assertEqual({i["updatedAt"] for i in items}, {"2026-12-03T11:59:59Z"})

    def test_the_loser_does_not_overwrite_changed_settings(self):
        other_request = ProfileStore(self.table, FakeCognito(), POOL)

        def second_request_creates_then_changes_settings():
            other_request.get_or_create(SUB)
            other_request.replace_settings(SUB, VALID)

        self.cognito.before_answer = second_request_creates_then_changes_settings
        _, payload = invoke("GET", "/me", sub=SUB)
        self.assertEqual(payload["settings"], VALID)


class Criterion3LaterGetWritesNothing(ProfileTestCase):
    def test_later_get_returns_the_stored_values(self):
        invoke("GET", "/me", sub=SUB)
        invoke("PUT", "/me", sub=SUB, body=VALID)
        status, payload = invoke("GET", "/me", sub=SUB)
        self.assertEqual((status, payload), (200, {"profile": {"email": "student@example.edu"}, "settings": VALID}))

    def test_later_get_writes_nothing_and_does_not_ask_cognito(self):
        invoke("GET", "/me", sub=SUB)
        before = self.all_items()
        self.cognito.calls.clear()
        client = self.table.meta.client
        with patch.object(client, "transact_write_items", wraps=client.transact_write_items) as transact, \
                patch.object(self.table, "put_item", wraps=self.table.put_item) as put:
            self.store.clock = lambda: "2027-01-01T00:00:00Z"
            invoke("GET", "/me", sub=SUB)
        transact.assert_not_called()
        put.assert_not_called()
        self.assertEqual(self.cognito.calls, [])
        self.assertEqual(self.all_items(), before)


class Criterion4PutReplacesSettings(ProfileTestCase):
    def test_put_returns_the_new_values(self):
        invoke("GET", "/me", sub=SUB)
        status, payload = invoke("PUT", "/me", sub=SUB, body=VALID)
        self.assertEqual((status, payload), (200, {"profile": {"email": "student@example.edu"}, "settings": VALID}))

    def test_put_replaces_the_whole_item(self):
        invoke("GET", "/me", sub=SUB)
        self.table.update_item(Key=froop_keys.settings(SUB), UpdateExpression="SET leftover = :x",
                               ExpressionAttributeValues={":x": "from an older version"})
        self.store.clock = lambda: "2026-12-04T09:00:00Z"
        invoke("PUT", "/me", sub=SUB, body=VALID)
        self.assertEqual(self.item(froop_keys.settings(SUB)), {
            "PK": f"USER#{SUB}", "SK": "SETTINGS", "itemType": "Settings", **VALID, "updatedAt": "2026-12-04T09:00:00Z",
        })

    def test_put_does_not_touch_the_profile(self):
        invoke("GET", "/me", sub=SUB)
        profile = self.item(froop_keys.profile(SUB))
        self.store.clock = lambda: "2026-12-04T09:00:00Z"
        invoke("PUT", "/me", sub=SUB, body=VALID)
        self.assertEqual(self.item(froop_keys.profile(SUB)), profile)

    def test_terms_are_stored_trimmed(self):
        body = dict(VALID, titleIncludes=["  intern  ", "new grad "])
        _, payload = invoke("PUT", "/me", sub=SUB, body=body)
        self.assertEqual(payload["settings"]["titleIncludes"], ["intern", "new grad"])

    def test_put_before_any_get_still_creates_the_profile(self):
        status, payload = invoke("PUT", "/me", sub=SUB, body=VALID)
        self.assertEqual((status, payload["profile"]), (200, {"email": "student@example.edu"}))
        self.assertIsNotNone(self.item(froop_keys.profile(SUB)))

    def test_the_limits_themselves_are_allowed(self):
        body = dict(VALID, titleIncludes=[f"{n:02d}" + "x" * 58 for n in range(20)], titleExcludes=[], locationIncludes=[])
        status, _ = invoke("PUT", "/me", sub=SUB, body=body)
        self.assertEqual(status, 200)


class Criterion5InvalidSettings(ProfileTestCase):
    INVALID = {
        "an unknown delivery mode": dict(VALID, deliveryMode="weekly"),
        "an empty delivery mode": dict(VALID, deliveryMode=""),
        "21 terms": dict(VALID, titleIncludes=[f"term {n}" for n in range(21)]),
        "21 terms in another list": dict(VALID, locationIncludes=[f"city {n}" for n in range(21)]),
        "an empty term": dict(VALID, titleExcludes=[""]),
        "a blank term": dict(VALID, titleExcludes=["   "]),
        "a 61-character term": dict(VALID, locationIncludes=["x" * 61]),
        "a repeated term": dict(VALID, titleIncludes=["intern", "intern"]),
        "a term repeated in another case": dict(VALID, titleIncludes=["Intern", "INTERN"]),
        "a term repeated after trimming": dict(VALID, titleIncludes=["intern", " intern "]),
        "a list that isn't a list": dict(VALID, titleIncludes="intern"),
        "a term that isn't text": dict(VALID, titleIncludes=[7]),
        "a missing list": {k: v for k, v in VALID.items() if k != "titleExcludes"},
    }

    def test_each_is_rejected_with_400_and_changes_nothing(self):
        invoke("GET", "/me", sub=SUB)
        before = self.all_items()
        for name, body in self.INVALID.items():
            with self.subTest(name):
                status, payload = invoke("PUT", "/me", sub=SUB, body=body)
                self.assertEqual(status, 400)
                self.assertEqual(sorted(payload["error"]), ["code", "message"])
                self.assertEqual(self.all_items(), before)

    def test_a_60_character_term_after_trimming_is_allowed(self):
        status, _ = invoke("PUT", "/me", sub=SUB, body=dict(VALID, titleIncludes=["  " + "x" * 60 + "  "]))
        self.assertEqual(status, 200)

    def test_the_error_names_the_field_not_the_value(self):
        secret = "Led a team of five engineers at Example Corp"
        _, payload = invoke("PUT", "/me", sub=SUB, body=dict(VALID, titleIncludes=[secret, secret]))
        self.assertIn("titleIncludes", payload["error"]["message"])
        self.assertNotIn("Example Corp", payload["error"]["message"])

    def test_invalid_settings_from_a_new_student_create_nothing(self):
        status, _ = invoke("PUT", "/me", sub=SUB, body=dict(VALID, deliveryMode="weekly"))
        self.assertEqual(status, 400)
        self.assertEqual(self.all_items(), [])


class Criterion6OneStudentAtATime(ProfileTestCase):
    def test_each_student_gets_their_own_profile_and_settings(self):
        _, mine = invoke("GET", "/me", sub=SUB)
        _, theirs = invoke("GET", "/me", sub=OTHER_SUB)
        self.assertEqual(mine["profile"]["email"], "student@example.edu")
        self.assertEqual(theirs["profile"]["email"], "other@example.edu")
        self.assertEqual(sorted((i["PK"], i["SK"]) for i in self.all_items()), sorted([
            (f"USER#{SUB}", "PROFILE"), (f"USER#{SUB}", "SETTINGS"),
            (f"USER#{OTHER_SUB}", "PROFILE"), (f"USER#{OTHER_SUB}", "SETTINGS"),
        ]))

    def test_one_students_put_does_not_change_anothers_settings(self):
        invoke("GET", "/me", sub=SUB)
        invoke("GET", "/me", sub=OTHER_SUB)
        theirs_before = [self.item(froop_keys.profile(OTHER_SUB)), self.item(froop_keys.settings(OTHER_SUB))]
        invoke("PUT", "/me", sub=SUB, body=VALID)
        self.assertEqual([self.item(froop_keys.profile(OTHER_SUB)), self.item(froop_keys.settings(OTHER_SUB))], theirs_before)
        _, theirs = invoke("GET", "/me", sub=OTHER_SUB)
        self.assertEqual(theirs["settings"], DEFAULTS)

    def test_another_students_id_in_the_request_is_never_used(self):
        invoke("GET", "/me", sub=OTHER_SUB)
        status, _ = invoke("PUT", "/me", sub=SUB, body=dict(VALID, sub=OTHER_SUB))
        self.assertEqual(status, 400)  # an unknown field, rejected before anything runs
        invoke("PUT", "/me", sub=SUB, body=VALID, query=f"sub={OTHER_SUB}&userId={OTHER_SUB}",
               headers={"x-sub": OTHER_SUB})
        _, theirs = invoke("GET", "/me", sub=OTHER_SUB)
        self.assertEqual(theirs["settings"], DEFAULTS)
        _, mine = invoke("GET", "/me", sub=SUB)
        self.assertEqual(mine["settings"], VALID)

    def test_every_read_and_write_names_the_callers_own_partition(self):
        client = self.table.meta.client
        seen = []
        real = client._make_api_call

        def record(operation, params):
            seen.append((operation, str(params)))
            return real(operation, params)

        with patch.object(client, "_make_api_call", side_effect=record):
            invoke("GET", "/me", sub=SUB)
            invoke("PUT", "/me", sub=SUB, body=VALID)
        self.assertTrue(seen)
        for operation, params in seen:
            self.assertIn(f"USER#{SUB}", params, operation)
            self.assertNotIn(OTHER_SUB, params, operation)
            self.assertNotIn(operation, ("Scan", "Query"))


if __name__ == "__main__":
    unittest.main()
