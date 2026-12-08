"""JDM-T03: the fixed Jobicy feed's subscriptions, as the Matcher sees them (JDM-I01 amendment A).

The API owns subscription writes (WEB-T07, `services/api/tests/test_sources_subscriptions.py`).
These tests cover the JDM side: shared postings reveal no subscriber, a new subscriber gets the
feed's existing eligible jobs, and unsubscribing stops new work without touching old matches.
"""
from froop_keys import JOBICY_SOURCE_ID, match, pending_discovery_item, subscription, work
from discovery_fanout import fanout_pending_page
from jobicy_postings import _decode, _encode, _utc_iso
from test_discovery_fanout import read, subscribe
from test_enrollment_backfill import backfill, enroll
from test_jobicy_postings import NOW, _put_posting, db  # noqa: F401  (db is a fixture)

MEMBERSHIP_FIELDS = {"sub", "subscriber", "subscribers", "subscriberCursor", "userId", "email"}


def _discover(db, number):
    client, table = db
    key = f"jobicy.{number}"
    _put_posting(client, table, number)
    mark = pending_discovery_item(JOBICY_SOURCE_ID, key)
    client.put_item(TableName=table, Item=_encode(dict(mark, itemType="PendingDiscovery",
                                                       postingKey=key, createdAt=NOW)))
    while (outcome := fanout_pending_page(client, table, key, clock=lambda: NOW)) == "more":
        pass
    return key, outcome


def _all_items(db):
    client, table = db
    items, kwargs = [], {"TableName": table}
    while True:
        page = client.scan(**kwargs)
        items += [_decode(i) for i in page["Items"]]
        if "LastEvaluatedKey" not in page:
            return items
        kwargs["ExclusiveStartKey"] = page["LastEvaluatedKey"]


def test_jdm_t03_criterion_2_shared_postings_reveal_no_membership(db):
    subscribe(db, "alice")
    subscribe(db, "bob", titleIncludes=["teacher"])  # filtered out: no work, and no trace of bob
    key, outcome = _discover(db, 1)
    assert outcome == "complete"
    for item in _all_items(db):
        if item["PK"].startswith("USER#"):
            continue
        # Postings, the source and its checkpoints are shared: none may name a student.
        assert not MEMBERSHIP_FIELDS & set(item), item["itemType"]
        assert "alice" not in str(item) and "bob" not in str(item), item["itemType"]
    # Each student's work sits only in that student's own partition.
    assert read(db, work("alice", "new:" + key))["PK"] == "USER#alice"
    assert read(db, work("bob", "new:" + key)) is None


def test_jdm_t03_criterion_4_a_new_subscriber_gets_the_feeds_existing_eligible_jobs(db):
    for i in (1, 2, 3):
        _put_posting(*db, i, title="Engineer", published_at=_utc_iso(NOW - i))
    enroll(db, "alice")
    assert backfill(db) == ["jobicy.1", "jobicy.2", "jobicy.3"]
    for i in (1, 2, 3):
        assert read(db, work("alice", f"new:jobicy.{i}"))["state"] == "pending"


def test_jdm_t03_criterion_4_unsubscribing_stops_new_work_and_keeps_old_matches(db):
    client, table = db
    subscribe(db, "alice")
    old = dict(match("alice", "jobicy.1"), itemType="Match", postingKey="jobicy.1", generation=1)
    client.put_item(TableName=table, Item=_encode(old))
    member = subscription("alice", JOBICY_SOURCE_ID)
    client.delete_item(TableName=table, Key=_encode({k: member[k] for k in ("PK", "SK")}))

    key, outcome = _discover(db, 2)
    assert outcome == "complete"
    assert read(db, work("alice", "new:" + key)) is None
    assert read(db, match("alice", "jobicy.1"))["generation"] == 1
