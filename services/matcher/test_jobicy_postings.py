"""JDM-T13: Matcher query, retention/eligibility, filter, and pending lifecycle tests against Moto."""
from datetime import datetime, timedelta, timezone

import boto3
from boto3.dynamodb.types import TypeSerializer
from moto import mock_aws
import pytest

from froop_keys import (
    JOBICY_SOURCE_ID,
    jobicy_posting_key,
    pending_discovery_item,
    posting,
    recent_postings_gsi1,
)
from froop_keys.testing import create_table
from jobicy_postings import (
    acknowledge_pending_discovery,
    is_jobicy_posting_eligible,
    list_pending_discoveries,
    load_posting_for_pending,
    matches_user_filters,
    query_recent_eligible_postings,
)

NOW = 1_764_720_000  # 2025-12-03T00:00:00Z
_serializer = TypeSerializer()


def _encode(item):
    return {k: _serializer.serialize(v) for k, v in item.items()}


@pytest.fixture
def db():
    with mock_aws():
        client = boto3.client("dynamodb", region_name="us-east-1")
        table = create_table(client)
        yield client, table


def _put_posting(
    client,
    table,
    job_id,
    *,
    title="Software Engineer",
    location="USA",
    published_at="2025-12-02T12:00:00Z",
    first_seen_at=NOW,
    expires_at=NOW + 30 * 86400,
    availability="advertised",
    active=None,
):
    key = jobicy_posting_key(job_id)
    item = {
        **posting(key),
        **recent_postings_gsi1(JOBICY_SOURCE_ID, published_at, key),
        "itemType": "Posting",
        "provider": "jobicy",
        "sourceId": JOBICY_SOURCE_ID,
        "postingKey": key,
        "jobPostId": str(job_id),
        "title": title,
        "company": "Example Corp",
        "location": location,
        "description": "Build distributed systems.",
        "applyUrl": f"https://jobicy.com/jobs/{job_id}-role",
        "attribution": "Jobicy",
        "publishedAt": published_at,
        "firstSeenAt": first_seen_at,
        "lastSeenAt": first_seen_at,
        "expiresAt": expires_at,
        "availability": availability,
    }
    if active is not None:
        item["active"] = active
    client.put_item(TableName=table, Item=_encode(item))
    return item


def _utc_offset(days_ago=0, hours_ago=0):
    dt = datetime.fromtimestamp(NOW, tz=timezone.utc) - timedelta(days=days_ago, hours=hours_ago)
    return dt.strftime("%Y-%m-%dT%H:%M:%SZ")


def test_recent_window_orders_by_published_at_and_enforces_seven_day_cutoff(db):
    client, table = db
    # Job 1 imported late (`firstSeenAt` = NOW), but published 5 days ago.
    _put_posting(client, table, 1, title="Junior Backend", published_at=_utc_offset(days_ago=5), first_seen_at=NOW)
    # Job 2 published 1 day ago (`firstSeenAt` older), so it must sort before job 1.
    _put_posting(client, table, 2, title="Junior API", published_at=_utc_offset(days_ago=1), first_seen_at=NOW - 3600)
    # Job 3 exact 7-day boundary.
    _put_posting(client, table, 3, title="Junior Systems", published_at=_utc_offset(days_ago=7))
    # Job 4 one second past the 7-day window -> excluded.
    old = _utc_offset(days_ago=7, hours_ago=1)
    _put_posting(client, table, 4, title="Junior Old", published_at=old)
    # Two posts at same publishedAt tie-break by descending postingKey.
    same_ts = _utc_offset(days_ago=2)
    _put_posting(client, table, 10, title="Junior A", published_at=same_ts)
    _put_posting(client, table, 20, title="Junior B", published_at=same_ts)

    settings = {"titleIncludes": ["junior"], "titleExcludes": [], "locationIncludes": []}
    results = query_recent_eligible_postings(client, table, settings, now=NOW, page_size=2)
    assert [r["postingKey"] for r in results] == ["jobicy.2", "jobicy.20", "jobicy.10", "jobicy.1", "jobicy.3"]


def test_pagination_and_filtering_apply_before_25_match_limit(db):
    client, table = db
    # Insert 45 recent postings over a 45-hour span:
    # - newest 12 fail user filters or expiry (still in table before TTL cleanup)
    # - next 33 pass filters; query must keep paginating and stop at exactly 25 matches.
    for i in range(1, 46):
        ts = _utc_offset(hours_ago=i)
        if i <= 4:
            _put_posting(client, table, i, title="Senior Intern", published_at=ts)  # excluded by titleExcludes
        elif i <= 8:
            _put_posting(client, table, i, title="Intern SWE", location="Europe", published_at=ts)  # fails location
        elif i <= 12:
            _put_posting(client, table, i, title="Intern SWE", expires_at=NOW - 1, published_at=ts)  # expired pre-TTL
        else:
            _put_posting(client, table, i, title="Software Intern", location="USA Remote", published_at=ts)

    settings = {
        "titleIncludes": ["intern"],
        "titleExcludes": ["senior"],
        "locationIncludes": ["usa"],
    }
    results = query_recent_eligible_postings(client, table, settings, now=NOW, page_size=5)
    assert len(results) == 25
    assert [r["postingKey"] for r in results] == [f"jobicy.{i}" for i in range(13, 38)]


def test_expiry_enforced_before_ttl_deletion_and_active_never_required(db):
    client, table = db
    # No `active` field, AND even `active=False` is not treated as closed for Jobicy (DB-I04 rev 2).
    no_active = _put_posting(client, table, 1, title="New Grad SWE", published_at=_utc_offset(hours_ago=1), active=None)
    inactive_attr = _put_posting(client, table, 2, title="New Grad SWE", published_at=_utc_offset(hours_ago=2), active=False)
    expired = _put_posting(client, table, 3, title="New Grad SWE", published_at=_utc_offset(hours_ago=1), expires_at=NOW)
    assert is_jobicy_posting_eligible(no_active, now=NOW, window_start_iso=_utc_offset(days_ago=7))
    assert is_jobicy_posting_eligible(inactive_attr, now=NOW, window_start_iso=_utc_offset(days_ago=7))
    assert not is_jobicy_posting_eligible(expired, now=NOW, window_start_iso=_utc_offset(days_ago=7))

    settings = {"titleIncludes": ["new grad"], "titleExcludes": [], "locationIncludes": []}
    results = query_recent_eligible_postings(client, table, settings, now=NOW)
    assert [r["postingKey"] for r in results] == ["jobicy.1", "jobicy.2"]


def test_stale_base_item_rechecked_consistently_after_gsi_read(db):
    client, table = db
    _put_posting(client, table, 1, title="Junior Developer", published_at=_utc_offset(hours_ago=1))
    # Delete base posting directly or test non-advertised base update doesn't fool consistent read.
    client.update_item(
        TableName=table,
        Key=_encode(posting("jobicy.1")),
        UpdateExpression="SET availability = :closed",
        ExpressionAttributeValues=_encode({":closed": "withdrawn"}),
    )
    settings = {"titleIncludes": ["junior"], "titleExcludes": [], "locationIncludes": []}
    assert query_recent_eligible_postings(client, table, settings, now=NOW) == []


def test_filter_rules_jdm009_and_default_student_terms():
    # Missing Settings => zero work, no implicit defaults.
    sample = {"title": "Ｊｕｎｉｏｒ\tSoftware   Developer", "location": "United   States (USA)"}
    assert not matches_user_filters(sample, None)

    # Empty lists impose no restrictions.
    assert matches_user_filters(sample, {"titleIncludes": [], "titleExcludes": [], "locationIncludes": []})

    # NFKC + casefold + whitespace collapsing works across include/exclude/location.
    assert matches_user_filters(sample, {
        "titleIncludes": ["intern", "junior  software"],
        "titleExcludes": [],
        "locationIncludes": ["  usa "],
    })

    # titleExcludes takes precedence over titleIncludes.
    assert not matches_user_filters(sample, {
        "titleIncludes": ["junior"],
        "titleExcludes": ["developer"],
        "locationIncludes": [],
    })

    # Missing/empty location fails a nonempty locationIncludes list (never inferred remote).
    no_loc = {"title": "Graduate Engineer", "location": ""}
    assert not matches_user_filters(no_loc, {"titleIncludes": [], "titleExcludes": [], "locationIncludes": ["remote"]})

    # Default DB-I05 amendment A terms: intern, junior, entry, new grad, graduate.
    defaults = {"titleIncludes": ["intern", "junior", "entry", "new grad", "graduate"],
                "titleExcludes": [], "locationIncludes": []}
    assert matches_user_filters({"title": "Entry-Level Backend Engineer", "location": ""}, defaults)
    assert not matches_user_filters({"title": "Staff Principal Architect", "location": "Remote"}, defaults)


def test_pending_pagination_expiry_and_safe_acknowledge(db):
    client, table = db
    _put_posting(client, table, 1, published_at=_utc_offset(days_ago=20), expires_at=NOW + 100)
    _put_posting(client, table, 2, published_at=_utc_offset(hours_ago=2), expires_at=NOW - 1)  # expired pre-TTL
    # Posting 3 missing (already expired & deleted by TTL)
    for ident in (1, 2, 3):
        key = f"jobicy.{ident}"
        client.put_item(TableName=table, Item=_encode({
            **pending_discovery_item(JOBICY_SOURCE_ID, key),
            "itemType": "PendingDiscovery",
            "postingKey": key,
            "createdAt": NOW - 60,
        }))

    rows = list_pending_discoveries(client, table, page_size=2)
    assert [r["postingKey"] for r in rows] == ["jobicy.1", "jobicy.2", "jobicy.3"]

    assert load_posting_for_pending(client, table, "jobicy.1", now=NOW)[0] == "eligible"
    assert load_posting_for_pending(client, table, "jobicy.2", now=NOW)[0] == "posting_expired"
    status3, item3 = load_posting_for_pending(client, table, "jobicy.3", now=NOW)
    assert status3 == "posting_expired" and item3 is None

    for key in ("jobicy.1", "jobicy.2", "jobicy.3"):
        acknowledge_pending_discovery(client, table, key)
    assert list_pending_discoveries(client, table) == []
    # Never recreate a missing Posting during pending resolution/ack.
    assert client.get_item(TableName=table, Key=_encode(posting("jobicy.3"))).get("Item") is None
