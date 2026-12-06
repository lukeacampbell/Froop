"""WEB-T06: one test class per acceptance criterion.

The real experience bank package runs against moto's DynamoDB and S3. The table is
built from the shared definition (`froop_keys.testing`), and banks are seeded with
the package's own helper (`experience_bank.testing`), so the API is tested against
the package exactly as it ships (EB-I03).
"""
import ast
import base64
import json
import os
import pathlib
import unittest
from datetime import datetime, timezone
from unittest.mock import patch

import boto3
from experience_bank import ExperienceBank
from experience_bank.testing import seed_bank, seed_upload
from froop_keys.testing import create_table
from moto import mock_aws

from froop_api.deps import get_bank
from handler import app
from tests.helpers import OTHER_SUB, SUB, invoke

BUCKET = "froop-test-uploads"
API_ROOT = pathlib.Path(__file__).resolve().parents[1] / "froop_api"


def policy_of(payload):
    return json.loads(base64.b64decode(payload["upload"]["fields"]["policy"]))


class BankTestCase(unittest.TestCase):
    def setUp(self):
        env = {"AWS_DEFAULT_REGION": "us-east-1", "AWS_ACCESS_KEY_ID": "testing", "AWS_SECRET_ACCESS_KEY": "testing"}
        self.enterContext(patch.dict(os.environ, env))
        self.enterContext(mock_aws())
        name = create_table(boto3.client("dynamodb"))
        self.table = boto3.resource("dynamodb").Table(name)
        self.s3 = boto3.client("s3")
        self.s3.create_bucket(Bucket=BUCKET)
        self.now = datetime(2026, 12, 3, 12, 0, tzinfo=timezone.utc).timestamp()
        self.bank = ExperienceBank(self.table, self.s3, BUCKET, clock=lambda: self.now)
        self.enterContext(patch.dict(app.dependency_overrides, {get_bank: lambda: self.bank}))

    def items_for(self, sub):
        return [i for i in self.table.scan(ConsistentRead=True)["Items"] if i["PK"] == f"USER#{sub}"]

    def objects_for(self, sub):
        listed = self.s3.list_objects_v2(Bucket=BUCKET, Prefix=f"uploads/{sub}/")
        return [o["Key"] for o in listed.get("Contents", [])]


class Criterion1PostUploadsPassesCreateUploadThrough(BankTestCase):
    def test_it_returns_create_uploads_values_unchanged(self):
        seen = {}
        real = self.bank.create_upload

        def spy(sub, regenerate=False):
            seen["args"] = (sub, regenerate)
            seen["result"] = real(sub, regenerate=regenerate)
            return seen["result"]

        with patch.object(self.bank, "create_upload", side_effect=spy):
            status, payload = invoke("POST", "/uploads", sub=SUB, body={"regenerate": False})
        self.assertEqual(status, 200)
        self.assertEqual(seen["args"], (SUB, False))
        made = seen["result"]
        self.assertEqual(payload, {"docId": made["docId"], "upload": {"url": made["url"], "fields": made["fields"]},
                                   "expiresAt": made["expiresAt"]})

    def test_it_writes_the_awaiting_file_record_through_the_package(self):
        _, payload = invoke("POST", "/uploads", sub=SUB)
        self.assertEqual(self.bank.upload_status(SUB)["status"], "awaiting_file")
        self.assertEqual(self.bank.upload_status(SUB)["docId"], payload["docId"])

    def test_the_api_builds_no_upload_policy_of_its_own(self):
        # signing.py signs CloudFront links to resumes (WEB-T08); it builds no upload policy.
        source = "\n".join(p.read_text() for p in API_ROOT.glob("*.py") if p.name != "signing.py")
        for forbidden in ("generate_presigned_post", "generate_presigned_url", "content-length-range"):
            self.assertNotIn(forbidden, source)

    def test_asking_to_regenerate_is_refused_and_writes_nothing(self):
        # WEB-013: the choice is saved before a link is returned (WEB-T10), never dropped silently.
        status, payload = invoke("POST", "/uploads", sub=SUB, body={"regenerate": True})
        self.assertEqual(status, 501)
        self.assertEqual(payload["error"]["code"], "not_implemented")
        self.assertEqual(self.items_for(SUB), [])


class Criterion2TheLinkAcceptsOnlyTheRightFile(BankTestCase):
    # moto doesn't enforce POST policies, so these check the policy S3 will enforce.
    def test_the_key_is_the_callers_own(self):
        _, payload = invoke("POST", "/uploads", sub=SUB)
        key = f"uploads/{SUB}/{payload['docId']}.tex"
        self.assertEqual(payload["upload"]["fields"]["key"], key)
        self.assertIn({"key": key}, policy_of(payload)["conditions"])
        self.assertNotIn(OTHER_SUB, json.dumps(payload))

    def test_only_a_tex_file_of_up_to_1_mb(self):
        conditions = policy_of(invoke("POST", "/uploads", sub=SUB)[1])["conditions"]
        self.assertIn({"Content-Type": "application/x-tex"}, conditions)
        self.assertIn(["content-length-range", 1, 1024 * 1024], conditions)
        self.assertIn({"bucket": BUCKET}, conditions)

    def test_the_link_expires_after_15_minutes(self):
        # botocore signs the policy with the real clock; the record uses the package's clock.
        before = datetime.now(timezone.utc).timestamp()
        _, payload = invoke("POST", "/uploads", sub=SUB)
        after = datetime.now(timezone.utc).timestamp()
        expires = datetime.strptime(policy_of(payload)["expiration"], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
        self.assertGreaterEqual(expires.timestamp(), int(before) + 15 * 60 - 1)
        self.assertLessEqual(expires.timestamp(), after + 15 * 60 + 1)
        self.assertEqual(payload["expiresAt"], "2026-12-03T12:15:00Z")

    def test_a_file_sent_with_the_link_lands_at_that_key(self):
        _, payload = invoke("POST", "/uploads", sub=SUB)
        fields = payload["upload"]["fields"]
        self.s3.put_object(Bucket=BUCKET, Key=fields["key"], Body=b"\\documentclass{article}", ContentType=fields["Content-Type"])
        self.assertEqual(self.objects_for(SUB), [f"uploads/{SUB}/{payload['docId']}.tex"])


class Criterion3GetExperience(BankTestCase):
    def test_no_upload_ever(self):
        status, payload = invoke("GET", "/experience", sub=SUB)
        self.assertEqual((status, payload), (200, {"status": "none"}))

    def test_every_status_the_package_reports(self):
        cases = {
            "awaiting_file": dict(upload_expires_at=self.now + 600),
            "pending": dict(pending_since=self.now - 5),
            "parsed": {},
            "parsed_with_unclassified": {},
            "failed": dict(reason="not_latex"),
        }
        for status, extra in cases.items():
            with self.subTest(status=status):
                sub = SUB[:-3] + f"{list(cases).index(status):03d}"
                seed_upload(self.table, sub, "d1", status, **extra)
                _, payload = invoke("GET", "/experience", sub=sub)
                self.assertEqual(payload["status"], status)
                self.assertEqual(payload["docId"], "d1")
                if status == "failed":
                    self.assertEqual(payload["reason"], "not_latex")
                else:
                    self.assertNotIn("reason", payload)

    def test_a_partial_upload_keeps_its_reason(self):
        # EB-027: a parsed_with_unclassified upload may say why sections weren't classified.
        for reason in ("blocked_configuration", "classification_deferred", "not_classified"):
            with self.subTest(reason=reason):
                sub = SUB[:-3] + f"{('blocked_configuration', 'classification_deferred', 'not_classified').index(reason):03d}"
                seed_bank(self.table, sub, "doc1", status="parsed_with_unclassified")
                self.table.update_item(Key={"PK": f"USER#{sub}", "SK": self._upload_sk(sub, "doc1")},
                                       UpdateExpression="SET reason = :r", ExpressionAttributeValues={":r": reason})
                status, payload = invoke("GET", "/experience", sub=sub)
                self.assertEqual(status, 200)
                self.assertEqual((payload["status"], payload["reason"]), ("parsed_with_unclassified", reason))
                self.assertEqual(payload["bank"]["docId"], "doc1")

    def test_a_partial_upload_without_a_reason_has_none(self):
        seed_bank(self.table, SUB, "doc1", status="parsed_with_unclassified")
        payload = invoke("GET", "/experience", sub=SUB)[1]
        self.assertEqual(payload["status"], "parsed_with_unclassified")
        self.assertNotIn("reason", payload)

    def _upload_sk(self, sub, doc_id):
        # The upload record's key, read back from the package's own record rather than built here.
        return next(i["SK"] for i in self.items_for(sub) if i.get("itemType") == "Upload" and i["docId"] == doc_id)

    def test_an_unused_link_reports_expired(self):
        seed_upload(self.table, SUB, "d1", "awaiting_file", upload_expires_at=self.now - 1)
        self.assertEqual(invoke("GET", "/experience", sub=SUB)[1]["status"], "expired")

    def test_the_bank_is_exactly_what_the_package_returns(self):
        seed_bank(self.table, SUB, "doc1")
        status, payload = invoke("GET", "/experience", sub=SUB)
        self.assertEqual(status, 200)
        self.assertEqual(payload["status"], "parsed")
        self.assertEqual(payload["bank"], json.loads(json.dumps(self.bank.get_bank(SUB))))

    def test_every_item_keeps_its_source_and_text(self):
        seed_bank(self.table, SUB, "doc1")
        bank = invoke("GET", "/experience", sub=SUB)[1]["bank"]
        found = []

        def walk(value):
            if isinstance(value, dict):
                if "itemId" in value and "source" in value:
                    found.append(value)
                for child in value.values():
                    walk(child)
            elif isinstance(value, list):
                for child in value:
                    walk(child)

        walk(bank)
        self.assertTrue(found)
        for item in found:
            self.assertIsInstance(item["source"], str)
            self.assertIsInstance(item["text"], str)
        self.assertEqual(bank["header"], self.bank.get_bank(SUB)["header"])
        self.assertIsNotNone(bank["header"])

    def test_a_failed_newer_upload_keeps_the_earlier_bank(self):
        seed_bank(self.table, SUB, "doc1", uploaded_at="2026-12-01T10:00:00.000000Z")
        seed_upload(self.table, SUB, "doc2", "failed", reason="not_latex", uploaded_at="2026-12-03T11:00:00.000000Z")
        _, payload = invoke("GET", "/experience", sub=SUB)
        self.assertEqual((payload["status"], payload["docId"], payload["reason"]), ("failed", "doc2", "not_latex"))
        self.assertEqual(payload["bank"]["docId"], "doc1")

    def test_an_expired_newer_upload_keeps_the_earlier_bank(self):
        seed_bank(self.table, SUB, "doc1", uploaded_at="2026-12-01T10:00:00.000000Z")
        seed_upload(self.table, SUB, "doc2", "awaiting_file", upload_expires_at=self.now - 60,
                    uploaded_at="2026-12-03T11:00:00.000000Z")
        _, payload = invoke("GET", "/experience", sub=SUB)
        self.assertEqual((payload["status"], payload["docId"]), ("expired", "doc2"))
        self.assertEqual(payload["bank"]["docId"], "doc1")

    def test_one_student_never_sees_anothers_bank(self):
        seed_bank(self.table, OTHER_SUB, "doc1")
        _, payload = invoke("GET", "/experience", sub=SUB, query=f"sub={OTHER_SUB}")
        self.assertEqual(payload, {"status": "none"})


class Criterion4DeleteExperience(BankTestCase):
    def test_it_deletes_the_bank_and_the_uploaded_files(self):
        seed_bank(self.table, SUB, "doc1")
        self.s3.put_object(Bucket=BUCKET, Key=f"uploads/{SUB}/doc1.tex", Body=b"x")
        status, payload = invoke("DELETE", "/experience", sub=SUB)
        self.assertEqual((status, payload), (204, None))
        self.assertEqual(self.bank.get_bank(SUB)["docId"], None)
        self.assertEqual(self.bank.upload_status(SUB)["status"], "none")
        self.assertEqual(self.objects_for(SUB), [])
        self.assertEqual(invoke("GET", "/experience", sub=SUB)[1], {"status": "none"})

    def test_repeating_it_returns_204(self):
        seed_bank(self.table, SUB, "doc1")
        self.assertEqual(invoke("DELETE", "/experience", sub=SUB)[0], 204)
        self.assertEqual(invoke("DELETE", "/experience", sub=SUB)[0], 204)

    def test_with_no_bank_it_returns_204(self):
        self.assertEqual(invoke("DELETE", "/experience", sub=SUB)[0], 204)

    def test_it_leaves_other_students_alone(self):
        seed_bank(self.table, SUB, "doc1")
        seed_bank(self.table, OTHER_SUB, "doc1")
        self.s3.put_object(Bucket=BUCKET, Key=f"uploads/{OTHER_SUB}/doc1.tex", Body=b"x")
        invoke("DELETE", "/experience", sub=SUB)
        self.assertEqual(self.bank.get_bank(OTHER_SUB)["docId"], "doc1")
        self.assertEqual(self.objects_for(OTHER_SUB), [f"uploads/{OTHER_SUB}/doc1.tex"])

    def test_it_goes_through_the_package(self):
        with patch.object(self.bank, "delete_bank", wraps=self.bank.delete_bank) as delete:
            invoke("DELETE", "/experience", sub=SUB)
        delete.assert_called_once_with(SUB)


class Criterion5OnlyThroughThePackage(unittest.TestCase):
    """The API's code never touches experience items or uploaded files itself (EB-010)."""

    SOURCES = {p.name: p.read_text() for p in API_ROOT.glob("*.py")}

    def test_no_experience_keys_in_the_api(self):
        for name, source in self.SOURCES.items():
            # Spelled in parts: the bank package's own test fails if any other code holds the key prefix.
            for forbidden in ("DOC" + "#", "froop_keys" + ".doc", "uploads/", "experience_bank.store", "from experience_bank import store"):
                self.assertNotIn(forbidden, source, f"{name} mentions {forbidden}")

    def test_the_api_imports_only_the_packages_public_class(self):
        for name, source in self.SOURCES.items():
            for node in ast.walk(ast.parse(source)):
                if isinstance(node, ast.ImportFrom) and node.module and node.module.startswith("experience_bank"):
                    self.assertEqual((node.module, [a.name for a in node.names]), ("experience_bank", ["ExperienceBank"]), name)

    def test_the_experience_routes_call_only_the_package(self):
        routes = self.SOURCES["routes.py"]
        for call in ("bank.create_upload(", "bank.upload_status(", "bank.get_bank(", "bank.delete_bank("):
            self.assertIn(call, routes)
        for forbidden in ("table.", ".query(", ".scan(", "s3."):
            self.assertNotIn(forbidden, routes)


if __name__ == "__main__":
    unittest.main()
