"""DB-T02: key builders, item-type registry, and size check, one test group per criterion."""
from datetime import datetime, timezone

import boto3
import pytest
from moto import mock_aws

import froop_keys as k
from froop_keys.testing import create_table

SUB = "3f1c2a9e-1111-2222-3333-444455556666"
UTC = timezone.utc


# Criterion 1: every key in the design --------------------------------------------

def test_1_user_items():
    assert k.profile(SUB) == {"PK": f"USER#{SUB}", "SK": "PROFILE"}
    assert k.settings(SUB) == {"PK": f"USER#{SUB}", "SK": "SETTINGS"}
    assert k.doc(SUB, "d1", "BULLET", "b7")["SK"] == "DOC#d1#BULLET#b7"


def test_1_sources_subscriptions_discovery():
    assert k.source_meta("jobicy.engineering") == {
        "PK": "SOURCE#jobicy.engineering", "SK": "META", "GSI1PK": "CATALOG", "GSI1SK": "SOURCE#jobicy.engineering"}
    assert k.subscription(SUB, "jobicy.engineering") == {
        "PK": f"USER#{SUB}", "SK": "SUB#jobicy.engineering",
        "GSI1PK": "SOURCE#jobicy.engineering#SUBSCRIBERS", "GSI1SK": f"USER#{SUB}"}
    assert k.discovery_checkpoint() == {"PK": "SOURCE#jobicy.engineering", "SK": "DISCOVERY"}
    assert k.pending_discovery_item("jobicy.engineering", "jobicy.9") == {
        "PK": "SOURCE#jobicy.engineering", "SK": "PENDING#jobicy.9"}


def test_1_postings_and_recent_index():
    assert k.posting("jobicy.42") == {"PK": "POSTING#jobicy.42", "SK": "META"}
    assert k.recent_postings_gsi1("jobicy.engineering", "2026-12-02T09:00:00Z", "jobicy.42") == {
        "GSI1PK": "SOURCE#jobicy.engineering#POSTINGS", "GSI1SK": "2026-12-02T09:00:00Z#jobicy.42"}
    with pytest.raises(ValueError):
        k.recent_postings_gsi1("jobicy.engineering", "2026-12-02 09:00", "jobicy.42")


def test_1_matches_feed_and_digest_marks():
    assert k.match(SUB, "jobicy.42") == {"PK": f"USER#{SUB}", "SK": "MATCH#jobicy.42"}
    assert k.match_feed_gsi3(SUB, "2026-12-02T15:04:05.123Z", "jobicy.42") == {
        "GSI3PK": f"USER#{SUB}#MATCHES", "GSI3SK": "2026-12-02T15:04:05.123Z#jobicy.42"}
    now = datetime(2026, 11, 20, 14, 20, tzinfo=UTC)
    assert k.digest_mark_gsi2("hourly", now, SUB, "2026-11-20T14:20:00Z", "jobicy.42") == {
        "GSI2PK": "DIGEST#hourly#2026-11-20T15", "GSI2SK": f"{SUB}#2026-11-20T14:20:00.000Z#jobicy.42"}


@pytest.mark.parametrize("given,canonical", [
    ("2026-12-02T10:00:00Z", "2026-12-02T10:00:00.000Z"),
    ("2026-12-02T10:00:00.1Z", "2026-12-02T10:00:00.100Z"),
    ("2026-12-02T10:00:00.123Z", "2026-12-02T10:00:00.123Z"),
    ("2026-12-02T10:00:00.123999Z", "2026-12-02T10:00:00.123Z"),
])
def test_1_created_at_has_one_precision_in_sort_keys(given, canonical):
    assert k.canonical_created_at(given) == canonical
    assert k.match_feed_gsi3(SUB, given, "jobicy.1")["GSI3SK"] == f"{canonical}#jobicy.1"
    now = datetime(2026, 12, 2, 10, 0, tzinfo=UTC)
    assert k.digest_mark_gsi2("daily", now, SUB, given, "jobicy.1")["GSI2SK"] == f"{SUB}#{canonical}#jobicy.1"


@pytest.mark.parametrize("bad", ["2026-13-02T10:00:00Z", "2026-02-30T10:00:00Z", "2026-12-02T24:00:00Z",
                                 "2026-12-02T10:00:00", "2026-12-02T10:00:00+00:00"])
def test_1_created_at_must_be_a_real_utc_time(bad):
    with pytest.raises(ValueError):
        k.match_feed_gsi3(SUB, bad, "jobicy.1")


@mock_aws
def test_1_match_feed_is_newest_first_across_mixed_precision():
    """Luke Campbell's PR #13 review: a whole-second createdAt sorted after a fractional one."""
    client = boto3.client("dynamodb", region_name="us-east-1")
    name = create_table(client)
    created = [("2026-12-02T10:00:00Z", "jobicy.1"), ("2026-12-02T10:00:00.100Z", "jobicy.2"),
               ("2026-12-02T09:59:59.999Z", "jobicy.3"), ("2026-12-02T10:00:01Z", "jobicy.4")]
    for created_at, key in created:
        item = {**k.match(SUB, key), **k.match_feed_gsi3(SUB, created_at, key)}
        client.put_item(TableName=name, Item={a: {"S": v} for a, v in item.items()})
    rows = client.query(TableName=name, IndexName="GSI3", KeyConditionExpression="GSI3PK = :pk",
                        ExpressionAttributeValues={":pk": {"S": k.matches_gsi3pk(SUB)}},
                        ScanIndexForward=False)["Items"]
    assert [r["GSI3SK"]["S"].split("#")[1] for r in rows] == ["jobicy.4", "jobicy.2", "jobicy.1", "jobicy.3"]


@pytest.mark.parametrize("mode,now,window", [
    ("hourly", datetime(2026, 11, 20, 14, 20, tzinfo=UTC), "2026-11-20T15"),
    ("hourly", datetime(2026, 11, 20, 23, 59, tzinfo=UTC), "2026-11-21T00"),
    ("hourly", datetime(2026, 11, 20, 15, 0, tzinfo=UTC), "2026-11-20T16"),
    ("daily", datetime(2026, 11, 20, 12, 59, tzinfo=UTC), "2026-11-20"),
    ("daily", datetime(2026, 11, 20, 13, 0, tzinfo=UTC), "2026-11-21"),
    ("daily", datetime(2026, 12, 31, 20, 0, tzinfo=UTC), "2027-01-01"),
])
def test_1_next_digest_window_follows_del_020(mode, now, window):
    assert k.next_digest_window(mode, now) == window


def test_1_work_and_budget():
    assert k.work(SUB, "match:jobicy.42")["SK"] == "WORK#match:jobicy.42"
    assert k.cost_reservation(SUB, "a1")["SK"] == "COSTRES#a1"
    assert k.user_cost_hour(SUB, "2026-12-02T15") == {"PK": f"USER#{SUB}", "SK": "COST#HOUR#2026-12-02T15"}
    assert k.platform_cost_hour("2026-12-02T15") == {"PK": "COST#HOUR#2026-12-02T15", "SK": "META"}
    assert k.platform_cost_day("2026-12-02") == {"PK": "COST#DAY#2026-12-02", "SK": "META"}


REQUEST = "3f2b8c1e-7a4d-4e6b-9c0d-1a2b3c4d5e6f"


def test_1_regeneration_keys_follow_db_i04_amendment_a():
    assert k.work(SUB, k.upload_regeneration_work_id("doc7"))["SK"] == "WORK#regen-upload:doc7"
    assert k.work(SUB, k.match_regeneration_work_id(REQUEST, "jobicy.42"))["SK"] == f"WORK#regen:{REQUEST}:jobicy.42"
    assert k.regeneration_request(SUB, REQUEST) == {"PK": f"USER#{SUB}", "SK": f"REGENREQ#{REQUEST}"}


def test_1_a_child_of_an_upload_fan_out_uses_the_upload_work_id_as_its_parent():
    parent = k.upload_regeneration_work_id("doc7")
    assert k.work(SUB, k.match_regeneration_work_id(parent, "jobicy.42"))["SK"] == "WORK#regen:regen-upload:doc7:jobicy.42"


@pytest.mark.parametrize("bad", ["regen-upload:", "regen-upload:doc 7", "regen-uploads:doc7", "regen:doc7"])
def test_1_a_malformed_upload_parent_is_refused(bad):
    with pytest.raises(ValueError):
        k.match_regeneration_work_id(bad, "jobicy.42")


def test_1_the_request_key_item_takes_only_a_uuid():
    with pytest.raises(ValueError):
        k.regeneration_request(SUB, k.upload_regeneration_work_id("doc7"))


@pytest.mark.parametrize("bad", ["", "not-a-uuid", REQUEST.upper(), "{" + REQUEST + "}", REQUEST + "x"])
def test_1_regeneration_request_ids_are_lower_case_uuids(bad):
    with pytest.raises(ValueError):
        k.regeneration_request(SUB, bad)
    with pytest.raises(ValueError):
        k.match_regeneration_work_id(bad, "jobicy.42")


def test_1_regeneration_work_ids_reject_unsafe_parts():
    with pytest.raises(ValueError):
        k.match_regeneration_work_id(REQUEST, "jobicy/42")
    with pytest.raises(ValueError):
        k.upload_regeneration_work_id("doc 7")


def test_1_recovery_checkpoint_follows_db_i04_amendment_d():
    assert k.recovery_checkpoint() == {"PK": "SYSTEM#JDM", "SK": "RECOVERY#matcher"}
    assert k.recovery_checkpoint("regen_v1")["SK"] == "RECOVERY#regen_v1"
    assert k.MATCHER_RECOVERY_SWEEP == "matcher"


def test_1_recovery_checkpoint_has_only_get_and_delete_keys():
    # No index keys: the checkpoint never shows up in a GSI1 to GSI3 query.
    assert set(k.recovery_checkpoint()) == {"PK", "SK"}


@pytest.mark.parametrize("bad", ["", "Matcher", "a#b", "a b", "x" * 65, None, 7])
def test_1_recovery_sweep_names_are_safe(bad):
    with pytest.raises(ValueError):
        k.recovery_checkpoint(bad)


def test_1_time_helpers_need_aware_datetimes():
    assert k.utc_hour(datetime(2026, 12, 2, 15, 30, tzinfo=UTC)) == "2026-12-02T15"
    with pytest.raises(ValueError):
        k.utc_date(datetime(2026, 12, 2))


# Criterion 2: Jobicy source ID and safe posting keys -------------------------------

def test_2_jobicy_ids():
    assert k.JOBICY_SOURCE_ID == "jobicy.engineering"
    assert k.jobicy_posting_key(42) == "jobicy.42"
    for bad in (0, -1, "42", 4.2, True):
        with pytest.raises(ValueError):
            k.jobicy_posting_key(bad)


@pytest.mark.parametrize("bad", ["", "a#b", "a/b", "a:b", "x" * 201, "jobicy 1", None])
def test_2_unsafe_posting_keys_are_rejected(bad):
    with pytest.raises(ValueError):
        k.posting(bad)


@pytest.mark.parametrize("bad", ["", "a#b", "USER#x", None])
def test_2_bad_subs_are_rejected(bad):
    with pytest.raises(ValueError):
        k.profile(bad)


# Criterion 3: the item-type registry -------------------------------------------------

def test_3_registered_types_pass_and_unknown_types_fail():
    k.check_item({"itemType": "Posting", **k.posting("jobicy.1")})
    for bad in ({"PK": "x"}, {"itemType": "DispatchCheckpoint"}, {"itemType": "posting"}):
        with pytest.raises(ValueError, match="Unregistered itemType"):
            k.check_item(bad)


def test_digest_send_is_one_item_per_student_mode_and_window():
    assert k.digest_send(SUB, "daily", "2027-01-15") == {"PK": f"USER#{SUB}", "SK": "DIGESTSEND#daily#2027-01-15"}
    assert k.digest_send(SUB, "hourly", "2027-01-15T15")["SK"] == "DIGESTSEND#hourly#2027-01-15T15"
    for mode, window in (("daily", "2027-01-15T15"), ("hourly", "2027-01-15"), ("instant", "2027-01-15")):
        with pytest.raises(ValueError):
            k.digest_send(SUB, mode, window)
    assert "DigestSend" in k.ITEM_TYPES  # DEL-027, Proposed


def test_3_registry_covers_every_contract_item_type():
    expected = {"Profile", "Settings", "Subscription", "Match", "Source", "Posting", "DiscoveryCheckpoint",
                "PendingDiscovery", "Work", "CostCounter", "CostReservation"}
    assert expected <= k.ITEM_TYPES
    assert "RegenerationRequest" in k.ITEM_TYPES  # DB-I04 amendment A
    assert "RecoveryCheckpoint" in k.ITEM_TYPES  # DB-I04 amendment D, Proposed


# Criterion 4: the 300 KiB ceiling -------------------------------------------------------

def test_4_size_check():
    small = {"itemType": "Posting", "description": "x" * 1000}
    assert 1000 < k.item_size(small) < 1100
    k.check_item(small)
    with pytest.raises(ValueError, match="over the"):
        k.check_item({"itemType": "Posting", "description": "x" * (300 * 1024)})


def test_4_size_counts_nested_and_multibyte_values():
    assert k.item_size({"s": "é"}) == 1 + 2
    assert k.item_size({"m": {"a": "bc"}}) > k.item_size({"m": "bc"})
    with pytest.raises(TypeError):
        k.item_size({"x": object()})


# Criterion 5: existing callers keep working through the package -------------------------

def test_5_jobicy_worker_imports_still_work():
    assert k.SOURCE_ID == "jobicy.engineering"
    assert k.jobicy_posting(7) == {"PK": "POSTING#jobicy.7", "SK": "META"}
    assert k.pending_discovery("jobicy.7")["GSI1PK"] == "DISCOVERY#jobicy.engineering#PENDING"
