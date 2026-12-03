"""DB-T02: key builders, item-type registry, and size check, one test group per criterion."""
from datetime import datetime, timezone

import pytest

import froop_keys as k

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
        "GSI2PK": "DIGEST#hourly#2026-11-20T15", "GSI2SK": f"{SUB}#2026-11-20T14:20:00Z#jobicy.42"}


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


def test_3_registry_covers_every_contract_item_type():
    expected = {"Profile", "Settings", "Subscription", "Match", "Source", "Posting", "DiscoveryCheckpoint",
                "PendingDiscovery", "Work", "CostCounter", "CostReservation"}
    assert expected <= k.ITEM_TYPES
    assert "RegenerationRequest" not in k.ITEM_TYPES  # waits on DB-I04 amendment A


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
