"""JDM-T08: JDM-I03 payload validation, SQS render handoff, recovery, and fencing tests."""
import json
from pathlib import Path
from unittest.mock import patch

import boto3
import pytest

from froop_keys import match, work
from jobicy_postings import _encode
from rank_work import process_ranking_batch
from render_handoff import (
    MAX_RENDER_PAYLOAD_BYTES,
    InvalidRenderPayload,
    RenderPayloadTooLarge,
    make_render_handoff,
    recover_render_pending_page,
    send_render_payload,
    validate_render_payload,
)
from test_bank_ranking import BANK
from test_discovery_fanout import JOB, db, read
from test_jobicy_postings import NOW
from test_match_creator import _setup_pipeline
from test_match_dispatch import queue


@pytest.fixture
def render_queue(db):
    sqs = boto3.client("sqs", region_name="us-east-1")
    return sqs, sqs.create_queue(QueueName="render")["QueueUrl"]


def _raw_bodies(q):
    sqs, url = q
    msgs = sqs.receive_message(QueueUrl=url, MaxNumberOfMessages=10).get("Messages", [])
    return [m["Body"] for m in msgs]


# Criterion 1: End-to-end Match creation -> stored JDM-I03 delivery -> SQS render queue -----------------

def test_1_end_to_end_ranking_match_creation_and_byte_equivalent_render_send(db, queue, render_queue):
    ranker, body, _ = _setup_pipeline(db, queue, delivery_mode="instant")
    handoff = make_render_handoff(*db, *render_queue, clock=lambda: NOW)
    result = process_ranking_batch(
        ranker,
        {"Records": [{"messageId": "m1", "body": body}]},
        handoff,
        lease_seconds=30,
        max_attempts=2,
    )
    assert result == {"batchItemFailures": []}

    work_row = read(db, work("alice", "new:" + JOB))
    assert work_row["state"] == "complete"
    assert work_row["renderQueueSentAt"] == NOW

    raw_bodies = _raw_bodies(render_queue)
    assert len(raw_bodies) == 1
    assert raw_bodies[0] == work_row["renderPayload"]
    sent = json.loads(raw_bodies[0])
    assert sent["schemaVersion"] == 1
    assert sent["sub"] == "alice"
    assert sent["postingKey"] == JOB
    assert sent["docId"] == BANK["docId"]
    assert sent["requestId"] == "new:" + JOB
    assert sent["generation"] == 1
    assert sent["reason"] == "new_match"
    assert sent["rankedExperiences"] and sent["rankedProjects"] and sent["skills"]


# Criterion 1: JDM-I03 validation and exact 200 KiB UTF-8 byte ceiling ----------------------------------

def test_1_validates_jdm_i03_contract_and_200kib_utf8_limit(db, queue, render_queue, capsys):
    ranker, body, _ = _setup_pipeline(db, queue, delivery_mode="daily")
    handoff = make_render_handoff(*db, *render_queue, clock=lambda: NOW)
    from match_creator import make_match_handoff

    # Commit match into render_pending without sending yet.
    assert process_ranking_batch(
        ranker,
        {"Records": [{"messageId": "m1", "body": body}]},
        make_match_handoff(*db, clock=lambda: NOW),
        lease_seconds=30,
        max_attempts=2,
    ) == {"batchItemFailures": []}

    work_key = work("alice", "new:" + JOB)
    base = json.loads(read(db, work_key)["renderPayload"])
    base["rankedSectionBullets"] = [{"bulletId": "b-sec-1", "score": 0.5}]

    # Multi-byte UTF-8 exceeding 200 KiB bytes (even though < 200*1024 Python chars) fails visibly without SQS send.
    base["rankedSectionBullets"].append({"bulletId": "\u00e9" * (MAX_RENDER_PAYLOAD_BYTES // 2 + 10), "score": 0.2})
    oversize_json = json.dumps(base, ensure_ascii=False, separators=(",", ":"))
    assert len(oversize_json.encode("utf-8")) > MAX_RENDER_PAYLOAD_BYTES
    db[0].update_item(
        TableName=db[1],
        Key=_encode(work_key),
        UpdateExpression="SET renderPayload = :p",
        ExpressionAttributeValues=_encode({":p": oversize_json}),
    )
    ranker.bedrock.converse.reset_mock()

    assert send_render_payload(*db, *render_queue, "alice", "new:" + JOB, clock=lambda: NOW) == "render_payload_too_large"
    assert _raw_bodies(render_queue) == []
    ranker.bedrock.converse.assert_not_called()
    row = read(db, work_key)
    assert row["state"] == "failed" and row["errorCode"] == "render_payload_too_large"
    assert "renderPayload" not in row
    logged = json.loads(capsys.readouterr().out.strip().splitlines()[-1])  # earlier lines: spend metric
    assert (logged["message"], logged["errorCode"], logged["service"]) == (
        "matcher_render_payload_invalid", "render_payload_too_large", "matcher")

    # Exact 200 KiB payload succeeds.
    del base["rankedSectionBullets"][-1]
    prefix_bytes = len(json.dumps({**base, "rankedSectionBullets": [{"bulletId": "", "score": 0.5}]},
                                  ensure_ascii=False, separators=(",", ":")).encode("utf-8"))
    pad = "b" * (MAX_RENDER_PAYLOAD_BYTES - prefix_bytes)
    base["rankedSectionBullets"] = [{"bulletId": pad, "score": 0.5}]
    exact_json = json.dumps(base, ensure_ascii=False, separators=(",", ":"))
    assert len(exact_json.encode("utf-8")) == MAX_RENDER_PAYLOAD_BYTES

    db[0].update_item(
        TableName=db[1],
        Key=_encode(work_key),
        UpdateExpression="SET #s = :rp, renderPayload = :p REMOVE errorCode",
        ExpressionAttributeNames={"#s": "state"},
        ExpressionAttributeValues=_encode({":rp": "render_pending", ":p": exact_json}),
    )
    assert send_render_payload(*db, *render_queue, "alice", "new:" + JOB, clock=lambda: NOW) == "sent"
    assert _raw_bodies(render_queue) == [exact_json]
    assert read(db, work_key)["state"] == "complete"


@pytest.mark.parametrize(
    "mutator",
    [
        lambda p: {**p, "schemaVersion": 2},
        lambda p: {**p, "reason": "unknown"},
        lambda p: {**p, "unexpectedField": True},
        lambda p: {k: v for k, v in p.items() if k != "skills"},
        lambda p: {**p, "docId": "different-doc"},
    ],
)
def test_1_invalid_jdm_i03_shape_fails_visibly_without_sending(db, queue, render_queue, mutator):
    ranker, body, _ = _setup_pipeline(db, queue, delivery_mode="daily")
    from match_creator import make_match_handoff

    process_ranking_batch(
        ranker,
        {"Records": [{"messageId": "m1", "body": body}]},
        make_match_handoff(*db, clock=lambda: NOW),
        lease_seconds=30,
        max_attempts=2,
    )
    work_key = work("alice", "new:" + JOB)
    bad = json.dumps(mutator(json.loads(read(db, work_key)["renderPayload"])))
    db[0].update_item(
        TableName=db[1],
        Key=_encode(work_key),
        UpdateExpression="SET renderPayload = :p",
        ExpressionAttributeValues=_encode({":p": bad}),
    )
    assert send_render_payload(*db, *render_queue, "alice", "new:" + JOB, clock=lambda: NOW) == "invalid_render_payload"
    assert _raw_bodies(render_queue) == []
    assert read(db, work_key)["state"] == "failed"
    assert read(db, work_key)["errorCode"] == "invalid_render_payload"


def test_1_validate_render_payload_rejects_oversize_and_non_json():
    with pytest.raises(RenderPayloadTooLarge):
        validate_render_payload("x" * (MAX_RENDER_PAYLOAD_BYTES + 1))
    with pytest.raises(InvalidRenderPayload):
        validate_render_payload("{not json")


# Criteria 2 and 4: Crash recovery, exact stored byte replay, and complete idempotency ----------------------

def test_2_and_4_failed_or_uncertain_sqs_send_recovers_byte_equivalently_and_never_replays_complete(db, queue, render_queue):
    ranker, body, _ = _setup_pipeline(db, queue, delivery_mode="daily")
    sqs_render, render_url = render_queue

    # 3a: Crash BEFORE SQS accepts during handoff_and_send.
    with patch.object(sqs_render, "send_message", side_effect=TimeoutError("network down")):
        res = process_ranking_batch(
            ranker,
            {"Records": [{"messageId": "m1", "body": body}]},
            make_render_handoff(*db, *render_queue, clock=lambda: NOW),
            lease_seconds=30,
            max_attempts=2,
        )
    assert res == {"batchItemFailures": [{"itemIdentifier": "m1"}]}
    work_key = work("alice", "new:" + JOB)
    stored_row = read(db, work_key)
    assert stored_row["state"] == "render_pending"
    exact_payload = stored_row["renderPayload"]
    assert _raw_bodies(render_queue) == []

    # 3b: SQS accepts, then crash loses acknowledgement BEFORE DynamoDB flips complete.
    ranker.bedrock.converse.reset_mock()
    real_transact = db[0].transact_write_items
    with patch.object(db[0], "transact_write_items", side_effect=TimeoutError("ddb timeout")), pytest.raises(
        TimeoutError
    ):
        cursor = None
        while True:
            cursor = recover_render_pending_page(*db, *render_queue, cursor=cursor, page_size=1, clock=lambda: NOW + 10)
            if cursor is None:
                break
    assert read(db, work_key)["state"] == "render_pending"
    assert _raw_bodies(render_queue) == [exact_payload]

    # 3c: Recovery completes on second pass with exact stored bytes and zero Bedrock re-ranking.
    with patch.object(db[0], "transact_write_items", wraps=real_transact):
        cursor = None
        while True:
            cursor = recover_render_pending_page(*db, *render_queue, cursor=cursor, page_size=1, clock=lambda: NOW + 20)
            if cursor is None:
                break
    ranker.bedrock.converse.assert_not_called()
    assert read(db, work_key)["state"] == "complete"
    assert read(db, work_key)["renderQueueSentAt"] == NOW + 20
    assert _raw_bodies(render_queue) == [exact_payload]

    # 3d: Re-running send or recovery on "complete" work must NEVER send to SQS again.
    assert send_render_payload(*db, *render_queue, "alice", "new:" + JOB, clock=lambda: NOW + 30) == "already_complete"
    cursor = None
    while True:
        cursor = recover_render_pending_page(*db, *render_queue, cursor=cursor, page_size=10, clock=lambda: NOW + 30)
        if cursor is None:
            break
    assert _raw_bodies(render_queue) == []


# Criterion 3: Stale generation and missing match guard --------------------------------------------------

def test_3_stale_generation_and_concurrent_match_bump_do_not_enqueue_stale_render(db, queue, render_queue):
    ranker, body, _ = _setup_pipeline(db, queue, delivery_mode="daily")
    from match_creator import make_match_handoff

    process_ranking_batch(
        ranker,
        {"Records": [{"messageId": "m1", "body": body}]},
        make_match_handoff(*db, clock=lambda: NOW),
        lease_seconds=30,
        max_attempts=2,
    )
    # Bump Match generation to 2 (as upload_regenerate admission would).
    db[0].update_item(
        TableName=db[1],
        Key=_encode(match("alice", JOB)),
        UpdateExpression="SET generation = :g",
        ExpressionAttributeValues=_encode({":g": 2}),
    )
    assert send_render_payload(*db, *render_queue, "alice", "new:" + JOB, clock=lambda: NOW) == "stale_generation"
    assert _raw_bodies(render_queue) == []
    row = read(db, work("alice", "new:" + JOB))
    assert row["state"] == "failed" and row["errorCode"] == "stale_generation"


def test_3_concurrent_generation_bump_during_finalize_marks_stale_generation(db, queue, render_queue):
    ranker, body, _ = _setup_pipeline(db, queue, delivery_mode="daily")
    from match_creator import make_match_handoff

    process_ranking_batch(
        ranker,
        {"Records": [{"messageId": "m1", "body": body}]},
        make_match_handoff(*db, clock=lambda: NOW),
        lease_seconds=30,
        max_attempts=2,
    )
    real_transact = db[0].transact_write_items
    bumped = False

    def bump_before_finalize(**kwargs):
        nonlocal bumped
        if not bumped:
            bumped = True
            db[0].update_item(
                TableName=db[1],
                Key=_encode(match("alice", JOB)),
                UpdateExpression="SET generation = :g",
                ExpressionAttributeValues=_encode({":g": 2}),
            )
        return real_transact(**kwargs)

    with patch.object(db[0], "transact_write_items", side_effect=bump_before_finalize):
        assert send_render_payload(*db, *render_queue, "alice", "new:" + JOB, clock=lambda: NOW) == "stale_generation"
    row = read(db, work("alice", "new:" + JOB))
    assert row["state"] == "failed" and row["errorCode"] == "stale_generation"


def test_recovery_skips_invalid_work_rows_with_safe_hashed_log(db, render_queue, capsys):
    db[0].put_item(
        TableName=db[1],
        Item=_encode({
            **work("alice", "bad"),
            "itemType": "Work",
            "workId": "mismatched-secret-work-id",
            "state": "render_pending",
        }),
    )
    assert recover_render_pending_page(*db, *render_queue, clock=lambda: NOW) is None
    assert _raw_bodies(render_queue) == []
    event = json.loads(capsys.readouterr().out.strip())
    assert event["message"] == "matcher_render_recovery_invalid_row" and event["service"] == "matcher"
    assert "keyHash" in event and "mismatched-secret" not in json.dumps(event)


def test_shared_render_contract_example():
    raw = (Path(__file__).parent / "contracts" / "new_match.json").read_text(encoding="utf-8")
    parsed = validate_render_payload(raw)
    assert parsed["rankedSectionBullets"] == [{"bulletId": "section-bullet-1", "score": 0.6}]


def test_jdm_t10_render_log_goes_through_the_helper_and_drops_forbidden_fields():
    from render_handoff import _emit
    lines = []
    _emit(lines.append, {"event": "x", "errorCode": "c", "description": "job text", "resume": "my words",
                         "email": "a@b.com", "prompt": "p"})
    out = json.loads(lines[0])
    assert out["message"] == "x" and out["errorCode"] == "c" and out["droppedFields"] == 4
    assert not any(w in lines[0] for w in ("job text", "my words", "a@b.com"))
