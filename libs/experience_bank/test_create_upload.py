"""EB-T02: create_upload and the presigned POST, one test group per acceptance criterion."""
import base64
import json
import time
from datetime import datetime, timezone

import boto3
import pytest
from moto import mock_aws

from experience_bank import ExperienceBank
from experience_bank import store
from experience_bank.bank import MAX_UPLOAD_BYTES
from experience_bank.testing import seed_bank
from froop_keys.testing import create_table

ALEX = "aaaaaaaa-0000-0000-0000-000000000001"
BUCKET = "froop-test-uploads"
NOW = 1_800_000_000  # 2027-01-15T08:00:00Z


@pytest.fixture
def env():
    with mock_aws():
        dynamo = boto3.resource("dynamodb", region_name="us-east-1")
        table = dynamo.Table(create_table(dynamo.meta.client))
        s3 = boto3.client("s3", region_name="us-east-1")
        s3.create_bucket(Bucket=BUCKET)
        clock = {"now": NOW}
        yield ExperienceBank(table, s3, BUCKET, clock=lambda: clock["now"]), table, clock


def policy_of(upload):
    return json.loads(base64.b64decode(upload["fields"]["policy"]))


def s3_would_accept(policy, *, key, content_type, size, bucket=BUCKET, at=None):
    """Evaluate a POST policy the way S3 does, for the condition kinds create_upload uses.

    moto doesn't enforce POST policies, so this checks the policy itself; the
    same rejections against the real bucket wait for OPS-T04 (see EB-T02 status).
    """
    expiration = datetime.strptime(policy["expiration"], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    if (at or datetime.now(timezone.utc)) > expiration:
        return False
    form = {"bucket": bucket, "key": key, "Content-Type": content_type}
    for condition in policy["conditions"]:
        if isinstance(condition, dict):
            (name, value), = condition.items()
            if form.get(name) != value:
                return False
        elif condition[0] == "content-length-range":
            if not condition[1] <= size <= condition[2]:
                return False
        elif condition[0] == "eq":
            if form.get(condition[1].lstrip("$")) != condition[2]:
                return False
    return True


# Criterion 1: the upload record -----------------------------------------------------------------

def test_1_writes_awaiting_file_record_without_ttl(env):
    bank, table, _ = env
    upload = bank.create_upload(ALEX, regenerate=True)
    record = table.get_item(Key=store.upload_key(ALEX, upload["docId"]))["Item"]
    assert record["status"] == "awaiting_file" and record["regenerate"] is True
    assert record["uploadExpiresAt"] == NOW + 900
    assert "expiresAt" not in record  # the TTL attribute (DB-Q10)
    assert bank.upload_status(ALEX) == {"status": "awaiting_file", "docId": upload["docId"]}


def test_1_each_call_gets_a_new_doc_id_and_regenerate_defaults_to_false(env):
    bank, table, _ = env
    first, second = bank.create_upload(ALEX), bank.create_upload(ALEX)
    assert first["docId"] != second["docId"]
    assert table.get_item(Key=store.upload_key(ALEX, first["docId"]))["Item"]["regenerate"] is False


@pytest.mark.parametrize("bad", ["yes", 1, None])
def test_1_regenerate_must_be_boolean(env, bad):
    bank, _, _ = env
    with pytest.raises(ValueError):
        bank.create_upload(ALEX, regenerate=bad)


def test_1_unused_link_becomes_expired(env):
    bank, _, clock = env
    bank.create_upload(ALEX)
    clock["now"] = NOW + 901
    assert bank.upload_status(ALEX)["status"] == "expired"


# Criterion 2: the presigned POST -------------------------------------------------------------------

def test_2_returns_doc_id_url_fields_and_expiry(env):
    bank, _, _ = env
    upload = bank.create_upload(ALEX)
    assert set(upload) == {"docId", "url", "fields", "expiresAt"}
    assert upload["expiresAt"] == "2027-01-15T08:15:00Z"
    assert upload["fields"]["key"] == f"uploads/{ALEX}/{upload['docId']}.tex"
    assert upload["fields"]["Content-Type"] == "application/x-tex"
    assert BUCKET in upload["url"]


def test_2_policy_fixes_key_type_size_and_15_minute_expiry(env):
    bank, _, _ = env
    upload = bank.create_upload(ALEX)
    policy = policy_of(upload)
    assert {"key": f"uploads/{ALEX}/{upload['docId']}.tex"} in policy["conditions"]
    assert {"Content-Type": "application/x-tex"} in policy["conditions"]
    assert ["content-length-range", 1, MAX_UPLOAD_BYTES] in policy["conditions"]
    expiration = datetime.strptime(policy["expiration"], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    assert abs(expiration.timestamp() - (time.time() + 900)) < 60


# Criterion 3: S3 rejects the wrong file (policy checked offline) -----------------------------------

def test_3_policy_accepts_a_valid_file(env):
    bank, _, _ = env
    upload = bank.create_upload(ALEX)
    assert s3_would_accept(policy_of(upload), key=upload["fields"]["key"], content_type="application/x-tex",
                           size=2048)


@pytest.mark.parametrize("change", [
    {"size": MAX_UPLOAD_BYTES + 1},
    {"size": 0},
    {"content_type": "application/pdf"},
    {"key": f"uploads/{ALEX}/someone-else.tex"},
    {"key": "uploads/bbbbbbbb-0000-0000-0000-000000000002/x.tex"},
    {"bucket": "another-bucket"},
])
def test_3_policy_rejects_wrong_size_type_key_or_bucket(env, change):
    bank, _, _ = env
    upload = bank.create_upload(ALEX)
    attempt = {"key": upload["fields"]["key"], "content_type": "application/x-tex", "size": 2048, **change}
    assert not s3_would_accept(policy_of(upload), **attempt)


def test_3_policy_rejects_after_15_minutes(env):
    bank, _, _ = env
    upload = bank.create_upload(ALEX)
    later = datetime.fromtimestamp(time.time() + 16 * 60, timezone.utc)
    assert not s3_would_accept(policy_of(upload), key=upload["fields"]["key"], content_type="application/x-tex",
                               size=10, at=later)


# Criterion 4: creating an upload doesn't change the current bank -----------------------------------

def test_4_current_bank_is_untouched(env):
    bank, table, _ = env
    seed_bank(table, ALEX, "doc1", uploaded_at="2026-12-01T10:00:00.000000Z")
    before = bank.get_bank(ALEX)
    upload = bank.create_upload(ALEX, regenerate=True)
    assert bank.get_bank(ALEX) == before
    assert bank.upload_status(ALEX)["docId"] == upload["docId"]  # the latest upload is the new one
    assert bank.upload_status(ALEX, upload["docId"])["isCurrentBank"] is False
    assert bank.upload_status(ALEX, "doc1")["isCurrentBank"] is True
