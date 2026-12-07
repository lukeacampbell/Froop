"""JDM-T07: conditional Match creation, feed/digest indexing, snapshot bounds, and race tests."""
from datetime import datetime, timezone
import json
from unittest.mock import Mock, patch

import boto3
from botocore.exceptions import ClientError
import pytest

from experience_bank import ExperienceBank
from experience_bank.testing import seed_bank
from froop_budget import Budget, Caps, ModelPrice, Pricing
from froop_keys import (
    JOBICY_SOURCE_ID,
    canonical_created_at,
    match,
    matches_gsi3pk,
    posting,
    settings,
    subscription,
    work,
)
from jobicy_postings import _decode, _encode, matches_user_filters
from match_creator import MAX_SNAPSHOT_BYTES, create_match, make_match_handoff
from rank_work import Limits, MatcherRanker, process_ranking_batch
from ranking_lease import RetryClaim
from test_bank_ranking import BANK, reply
from test_discovery_fanout import JOB, db, read, run, subscribe
from test_jobicy_postings import NOW, _put_posting
from test_match_dispatch import drain, queue
from test_ranking_lease import claim

UTC = timezone.utc


def _epoch(dt):
    return int(dt.timestamp())


def _setup_pipeline(db, queue, *, delivery_mode="daily", discovery_origin=None, clock_fn=lambda: NOW, **filter_overrides):
    client, table = db
    subscribe(db, "alice", deliveryMode=delivery_mode, **filter_overrides)
    run(db, sqs=queue[0], queue_url=queue[1])
    body = json.dumps(drain(queue)[0])
    work_key = work("alice", "new:" + JOB)
    if discovery_origin is not None:
        client.update_item(
            TableName=table,
            Key=_encode(work_key),
            UpdateExpression="SET discoveryOrigin = :origin",
            ExpressionAttributeValues=_encode({":origin": discovery_origin}),
        )

    table_res = boto3.resource("dynamodb", region_name="us-east-1").Table(table)
    seed_bank(table_res, "alice", BANK["docId"])
    bank = ExperienceBank(table_res, None, "unused")
    budget = Budget(
        client,
        table,
        caps=Caps(5000, 5000, 5000),
        region="us-east-1",
        model_id="fixture",
        caller="matcher",
        pricing_version="v1",
        pricing=Pricing("v1", {("us-east-1", "fixture"): ModelPrice(100, 200)}),
    )
    runtime = Mock()
    runtime.count_tokens.return_value = {"inputTokens": 100}
    runtime.converse.side_effect = reply
    ranker = MatcherRanker(client, table, bank, budget, runtime, Limits("fixture", 200, 500), clock=clock_fn)
    return ranker, body, bank


# Criterion 1: normalized literal substring filters.
@pytest.mark.parametrize(("row", "settings_row", "expected"), [
    ({"title": "Internship"}, {"titleIncludes": ["missing", "intern"]}, True),
    ({"title": "Internal Tools"}, {"titleIncludes": [" INTERN "]}, True),
    ({"title": "Engineer"}, {}, True),
    ({"title": "Remote Engineer"}, {"locationIncludes": ["remote"]}, False),
    ({"title": "Engineer"}, None, False),
])
def test_1_literal_filters(row, settings_row, expected):
    assert matches_user_filters(row, settings_row) is expected


# Criterion 3: Match creation, DB-Q11 top-level feed attributes, Work render_pending transition -----------

def test_3_creates_match_and_transitions_work_to_render_pending(db, queue):
    ranker, body, bank = _setup_pipeline(db, queue, delivery_mode="instant")
    event = {"Records": [{"messageId": "m1", "body": body}]}
    result = process_ranking_batch(
        ranker,
        event,
        make_match_handoff(*db, clock=lambda: NOW),
        lease_seconds=30,
        max_attempts=2,
    )
    assert result == {"batchItemFailures": []}

    work_row = read(db, work("alice", "new:" + JOB))
    assert work_row["state"] == "render_pending"
    assert "leaseOwner" not in work_row and "leaseUntil" not in work_row
    assert work_row["docId"] == BANK["docId"]
    assert work_row["rankingVersion"] == "ranking_v1"
    saved_payload = json.loads(work_row["renderPayload"])
    assert saved_payload["reason"] == "new_match" and saved_payload["generation"] == 1

    match_row = read(db, match("alice", JOB))
    assert match_row is not None
    expected_created = canonical_created_at(datetime.fromtimestamp(NOW, tz=UTC).strftime("%Y-%m-%dT%H:%M:%SZ"))
    assert match_row["itemType"] == "Match"
    assert match_row["postingKey"] == JOB
    assert match_row["createdAt"] == expected_created
    assert match_row["docId"] == BANK["docId"]
    assert match_row["requestId"] == "new:" + JOB
    assert match_row["generation"] == 1
    assert match_row["deliveryMode"] == "instant"
    assert match_row["rankingVersion"] == "ranking_v1"
    assert match_row["renderStatus"] == "pending"
    assert match_row["GSI3PK"] == matches_gsi3pk("alice")
    assert match_row["GSI3SK"] == f"{expected_created}#{JOB}"
    assert "GSI2PK" not in match_row and "GSI2SK" not in match_row

    snapshot = match_row["postingSnapshot"]
    assert snapshot == {
        "title": "Software Engineer",
        "company": "Example Corp",
        "location": "USA",
        "applyUrl": "https://jobicy.com/jobs/1-role",
        "description": "Build distributed systems.",
        "attribution": "Jobicy",
    }
    # DB-Q11: top-level copies match immutable snapshot identically and are projected in GSI3.
    assert (match_row["title"], match_row["company"], match_row["location"]) == (
        snapshot["title"],
        snapshot["company"],
        snapshot["location"],
    )
    feed = db[0].query(
        TableName=db[1],
        IndexName="GSI3",
        KeyConditionExpression="GSI3PK = :pk",
        ExpressionAttributeValues=_encode({":pk": matches_gsi3pk("alice")}),
        ScanIndexForward=False,
    )["Items"]
    feed_row = _decode(feed[0])
    assert (feed_row["title"], feed_row["company"], feed_row["location"], feed_row["renderStatus"]) == (
        "Software Engineer",
        "Example Corp",
        "USA",
        "pending",
    )


# Criteria 3 and 5: Digest marks, exact UTC boundaries, and subscription_backfill override --------------------

@pytest.mark.parametrize(
    "mode,when,expected_bucket",
    [
        ("hourly", datetime(2026, 11, 20, 14, 59, 59, tzinfo=UTC), "DIGEST#hourly#2026-11-20T15"),
        ("hourly", datetime(2026, 11, 20, 15, 0, 0, tzinfo=UTC), "DIGEST#hourly#2026-11-20T16"),
        ("daily", datetime(2026, 11, 20, 12, 59, 59, tzinfo=UTC), "DIGEST#daily#2026-11-20"),
        ("daily", datetime(2026, 11, 20, 13, 0, 0, tzinfo=UTC), "DIGEST#daily#2026-11-21"),
        ("daily", datetime(2026, 12, 31, 13, 0, 0, tzinfo=UTC), "DIGEST#daily#2027-01-01"),
    ],
)
def test_3_digest_marks_target_next_strictly_future_window(db, queue, mode, when, expected_bucket):
    ts = _epoch(when)
    _put_posting(*db, 1, expires_at=ts + 86400)
    ranker, body, _ = _setup_pipeline(db, queue, delivery_mode=mode, clock_fn=lambda: ts)
    event = {"Records": [{"messageId": "m1", "body": body}]}
    assert process_ranking_batch(
        ranker,
        event,
        make_match_handoff(*db, clock=lambda: ts),
        lease_seconds=30,
        max_attempts=2,
    ) == {"batchItemFailures": []}

    match_row = read(db, match("alice", JOB))
    assert match_row["deliveryMode"] == mode
    assert match_row["GSI2PK"] == expected_bucket
    assert match_row["GSI2SK"] == f"alice#{match_row['createdAt']}#{JOB}"

    bucket_rows = db[0].query(
        TableName=db[1],
        IndexName="GSI2",
        KeyConditionExpression="GSI2PK = :pk",
        ExpressionAttributeValues=_encode({":pk": expected_bucket}),
    )["Items"]
    assert [_decode(row)["SK"] for row in bucket_rows] == [f"MATCH#{JOB}"]


def test_5_subscription_backfill_forces_daily_delivery_and_digest_mark(db, queue):
    when = datetime(2026, 11, 20, 12, 30, 0, tzinfo=UTC)
    ts = _epoch(when)
    _put_posting(*db, 1, expires_at=ts + 86400)
    ranker, body, _ = _setup_pipeline(
        db,
        queue,
        delivery_mode="instant",
        discovery_origin="subscription_backfill",
        clock_fn=lambda: ts,
    )
    event = {"Records": [{"messageId": "m1", "body": body}]}
    assert process_ranking_batch(
        ranker,
        event,
        make_match_handoff(*db, clock=lambda: ts),
        lease_seconds=30,
        max_attempts=2,
    ) == {"batchItemFailures": []}

    match_row = read(db, match("alice", JOB))
    assert match_row["deliveryMode"] == "daily"
    assert match_row["GSI2PK"] == "DIGEST#daily#2026-11-20"
    assert match_row["GSI2SK"] == f"alice#{match_row['createdAt']}#{JOB}"


# Criterion 4: Duplicate Match preservation and safe replay ----------------------------------------------

def test_4_existing_match_is_never_overwritten_and_replay_is_harmless(db, queue):
    ranker, body, bank = _setup_pipeline(db, queue, delivery_mode="daily")
    existing = {
        **match("alice", JOB),
        "itemType": "Match",
        "postingKey": JOB,
        "postingSnapshot": {
            "title": "Original Title",
            "company": "Original Co",
            "location": "Remote",
            "applyUrl": "https://jobicy.com/jobs/original",
            "description": "Original description.",
            "attribution": "Jobicy",
        },
        "title": "Original Title",
        "company": "Original Co",
        "location": "Remote",
        "createdAt": "2025-11-01T00:00:00.000Z",
        "docId": "older-doc",
        "requestId": "prior-req",
        "generation": 3,
        "deliveryMode": "instant",
        "rankingVersion": "ranking_v1",
        "renderStatus": "rendered",
        "notifyStatus": "sent",
        "pdfKey": f"resume/alice/{JOB}/g3.pdf",
    }
    db[0].put_item(TableName=db[1], Item=_encode(existing))

    lease = claim(db, body, NOW)
    payload = ranker.rank(lease)
    assert payload is not None
    outcome = create_match(
        *db,
        lease,
        payload,
        bank.current_document_condition("alice", payload["docId"]),
        clock=lambda: NOW,
    )
    assert outcome == "match_already_exists"
    assert read(db, match("alice", JOB)) == existing
    work_row = read(db, work("alice", "new:" + JOB))
    assert work_row["state"] == "complete" and work_row["errorCode"] == "match_already_exists"

    # Replaying the message after completion must not touch existing match or call Bedrock again.
    ranker.bedrock.converse.reset_mock()
    assert process_ranking_batch(
        ranker,
        {"Records": [{"messageId": "m-replay", "body": body}]},
        make_match_handoff(*db, clock=lambda: NOW),
        lease_seconds=30,
        max_attempts=2,
    ) == {"batchItemFailures": []}
    ranker.bedrock.converse.assert_not_called()
    assert read(db, match("alice", JOB)) == existing


def test_4_replay_after_render_pending_does_not_rerank(db, queue):
    ranker, body, _ = _setup_pipeline(db, queue, delivery_mode="hourly")
    event = {"Records": [{"messageId": "m1", "body": body}]}
    handoff = make_match_handoff(*db, clock=lambda: NOW)
    assert process_ranking_batch(ranker, event, handoff, lease_seconds=30, max_attempts=2) == {
        "batchItemFailures": []
    }
    first_match = read(db, match("alice", JOB))
    ranker.bedrock.converse.reset_mock()

    assert process_ranking_batch(ranker, event, handoff, lease_seconds=30, max_attempts=2) == {
        "batchItemFailures": []
    }
    ranker.bedrock.converse.assert_not_called()
    assert read(db, match("alice", JOB)) == first_match


# Criterion 2: authoritative rechecks. test_bank_ranking.py covers skipping ranking for filtered jobs.

def test_2_replaced_bank_during_commit_parks_work_and_retries_current_doc(db, queue):
    ranker, body, bank = _setup_pipeline(db, queue, delivery_mode="daily")
    lease = claim(db, body, NOW)
    payload = ranker.rank(lease)
    assert payload is not None
    doc_cond = bank.current_document_condition("alice", payload["docId"])

    table_res = boto3.resource("dynamodb", region_name="us-east-1").Table(db[1])
    seed_bank(table_res, "alice", "replacement-doc")

    assert create_match(*db, lease, payload, doc_cond, clock=lambda: NOW) == "bank_changed"
    assert read(db, match("alice", JOB)) is None
    parked = read(db, work("alice", "new:" + JOB))
    assert parked["state"] == "pending" and parked["errorCode"] == "bank_changed"
    assert "renderPayload" not in parked and "matchQueueSentAt" not in parked
    assert parked["attemptCount"] == 0

    # Retrying the message ranks the replacement bank and commits the match under replacement-doc.
    assert process_ranking_batch(
        ranker,
        {"Records": [{"messageId": "m2", "body": body}]},
        make_match_handoff(*db, clock=lambda: NOW),
        lease_seconds=30,
        max_attempts=2,
    ) == {"batchItemFailures": []}
    created = read(db, match("alice", JOB))
    assert created is not None and created["docId"] == "replacement-doc"
    assert "errorCode" not in read(db, work("alice", "new:" + JOB))


@pytest.mark.parametrize("race", ["unsubscribed", "posting_expired", "filtered", "missing_settings"])
def test_2_concurrent_invalidation_during_transact_write_aborts_match(db, queue, race):
    ranker, body, bank = _setup_pipeline(db, queue, delivery_mode="daily")
    lease = claim(db, body, NOW)
    payload = ranker.rank(lease)
    doc_cond = bank.current_document_condition("alice", payload["docId"])

    client, table = db
    real_transact = client.transact_write_items
    triggered = False

    def mutate_before_commit(**kwargs):
        nonlocal triggered
        if not triggered:
            triggered = True
            if race == "unsubscribed":
                sub_key = subscription("alice", JOBICY_SOURCE_ID)
                client.delete_item(TableName=table, Key=_encode({"PK": sub_key["PK"], "SK": sub_key["SK"]}))
            elif race == "posting_expired":
                _put_posting(client, table, 1, expires_at=NOW)
            elif race == "filtered":
                subscribe(db, "alice", deliveryMode="daily", titleExcludes=["Engineer"])
            elif race == "missing_settings":
                set_key = settings("alice")
                client.delete_item(TableName=table, Key=_encode({"PK": set_key["PK"], "SK": set_key["SK"]}))
        return real_transact(**kwargs)

    expected_outcome = "filtered" if race == "missing_settings" else race
    with patch.object(client, "transact_write_items", side_effect=mutate_before_commit):
        outcome = create_match(*db, lease, payload, doc_cond, clock=lambda: NOW)
    assert outcome == expected_outcome
    assert read(db, match("alice", JOB)) is None
    work_row = read(db, work("alice", "new:" + JOB))
    assert work_row["state"] == "failed" and work_row["errorCode"] == expected_outcome


def test_2_concurrent_delivery_mode_change_commits_new_mode(db, queue):
    ranker, body, bank = _setup_pipeline(db, queue, delivery_mode="instant")
    lease = claim(db, body, NOW)
    payload = ranker.rank(lease)
    doc_cond = bank.current_document_condition("alice", payload["docId"])

    client = db[0]
    real_transact = client.transact_write_items
    switched = False

    def change_mode_once(**kwargs):
        nonlocal switched
        if not switched:
            switched = True
            subscribe(db, "alice", deliveryMode="hourly")
        return real_transact(**kwargs)

    with patch.object(client, "transact_write_items", side_effect=change_mode_once):
        assert create_match(*db, lease, payload, doc_cond, clock=lambda: NOW) == "created"
    created = read(db, match("alice", JOB))
    assert created["deliveryMode"] == "hourly" and "GSI2PK" in created


# Criterion 5: serialized item and snapshot ceilings.
def test_5_oversized_match_fails_without_writing_match(db, queue, monkeypatch):
    ranker, body, bank = _setup_pipeline(db, queue)
    lease = claim(db, body, NOW)
    payload = ranker.rank(lease)
    condition = bank.current_document_condition("alice", payload["docId"])
    monkeypatch.setattr("froop_keys.items.MAX_ITEM_BYTES", 1)
    assert create_match(*db, lease, payload, condition, clock=lambda: NOW) == "match_too_large"
    assert read(db, match("alice", JOB)) is None
    parked = read(db, work("alice", "new:" + JOB))
    assert (parked["state"], parked["errorCode"]) == ("failed", "match_too_large")


def test_5_snapshot_128kib_boundary_and_utf8_rejection(db, queue):
    ranker, body, bank = _setup_pipeline(db, queue, delivery_mode="instant")
    lease = claim(db, body, NOW)
    payload = ranker.rank(lease)
    doc_cond = bank.current_document_condition("alice", payload["docId"])

    # Measure exact overhead of an empty description so we hit 128 KiB + 1 byte in UTF-8.
    base_snapshot = {
        "title": "Software Engineer",
        "company": "Example Corp",
        "location": "USA",
        "applyUrl": "https://jobicy.com/jobs/1-role",
        "description": "",
        "attribution": "Jobicy",
    }
    overhead = len(json.dumps(base_snapshot, ensure_ascii=False, separators=(",", ":")).encode("utf-8"))
    exact_limit_desc = "a" * (MAX_SNAPSHOT_BYTES - overhead)

    # First prove multi-byte UTF-8 over the byte limit (fewer chars than 128 KiB, > 128 KiB UTF-8 bytes) fails!
    over_utf8 = "\u00e9" * (MAX_SNAPSHOT_BYTES // 2 + 1)
    client, table = db
    client.update_item(
        TableName=table,
        Key=_encode(posting(JOB)),
        UpdateExpression="SET description = :d",
        ExpressionAttributeValues=_encode({":d": over_utf8}),
    )
    assert create_match(*db, lease, payload, doc_cond, clock=lambda: NOW) == "snapshot_too_large"
    assert read(db, match("alice", JOB)) is None
    work_row = read(db, work("alice", "new:" + JOB))
    assert work_row["state"] == "failed" and work_row["errorCode"] == "snapshot_too_large"

    # Now re-seed work cleanly at the exact 128 KiB UTF-8 byte boundary and confirm it succeeds!
    client.update_item(
        TableName=table,
        Key=_encode(work("alice", "new:" + JOB)),
        UpdateExpression="SET #s = :pending, attemptCount = :zero REMOVE errorCode, leaseOwner, leaseUntil",
        ExpressionAttributeNames={"#s": "state"},
        ExpressionAttributeValues=_encode({":pending": "pending", ":zero": 0}),
    )
    client.update_item(
        TableName=table,
        Key=_encode(posting(JOB)),
        UpdateExpression="SET description = :d",
        ExpressionAttributeValues=_encode({":d": exact_limit_desc}),
    )
    lease2 = claim(db, body, NOW + 1)
    doc_cond2 = bank.current_document_condition("alice", payload["docId"])
    assert create_match(*db, lease2, payload, doc_cond2, clock=lambda: NOW + 1) == "created"
    assert len(read(db, match("alice", JOB))["postingSnapshot"]["description"]) == len(exact_limit_desc)


def test_2_stale_lease_is_rejected_without_creating_match(db, queue):
    ranker, body, bank = _setup_pipeline(db, queue, delivery_mode="daily")
    first = claim(db, body, NOW)
    payload = ranker.rank(first)
    doc_cond = bank.current_document_condition("alice", payload["docId"])
    second = claim(db, body, NOW + 31)
    assert second.lease_generation > first.lease_generation

    with pytest.raises(RetryClaim, match="lease_lost"):
        create_match(*db, first, payload, doc_cond, clock=lambda: NOW + 32)
    assert read(db, match("alice", JOB)) is None
    assert create_match(*db, second, payload, doc_cond, clock=lambda: NOW + 32) == "created"


def test_2_cancellation_fallback_without_reasons_still_handles_bank_changed(db, queue):
    ranker, body, bank = _setup_pipeline(db, queue, delivery_mode="daily")
    lease = claim(db, body, NOW)
    payload = ranker.rank(lease)
    doc_cond = bank.current_document_condition("alice", payload["docId"])
    table_res = boto3.resource("dynamodb", region_name="us-east-1").Table(db[1])
    seed_bank(table_res, "alice", "replacement-doc")

    err = ClientError(
        {"Error": {"Code": "TransactionCanceledException", "Message": "Canceled"}},
        "TransactWriteItems",
    )
    with patch.object(db[0], "transact_write_items", side_effect=err):
        assert create_match(*db, lease, payload, doc_cond, clock=lambda: NOW) == "bank_changed"
    assert read(db, work("alice", "new:" + JOB))["state"] == "pending"
