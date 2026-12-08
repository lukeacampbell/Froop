"""JDM-T10: offline tests for MatcherConfig, SQS batch handler, fenced RecoveryCheckpoint, and safe logging."""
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
    match,
    recovery_checkpoint,
    work,
)
from handler import MatcherConfig, lambda_handler, process_event
from jobicy_postings import _encode
from rank_work import Limits, MatcherRanker
from test_bank_ranking import BANK, reply
from test_discovery_fanout import JOB, MARK, db, read, run, subscribe
from test_enrollment_backfill import enroll
from test_jobicy_postings import NOW, _put_posting
from test_match_dispatch import drain, parked, queue
from test_render_handoff import _raw_bodies, render_queue


class _Context:
    def __init__(self, remaining_ms=120_000, request_id="req-1", function_name="froop-dev-matcher"):
        self._remaining = remaining_ms
        self.aws_request_id = request_id
        self.function_name = function_name

    def get_remaining_time_in_millis(self):
        return self._remaining


def _config(table, match_url, render_url, **overrides):
    return MatcherConfig(
        table_name=table,
        match_queue_url=match_url,
        render_queue_url=render_url,
        model_id="fixture",
        **overrides,
    )


def _ranker(db, *, clock_fn=lambda: NOW):
    client, table = db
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
    return ranker, bank


# 1. Config validation and import-time isolation ---------------------------------------------------------

def test_config_requires_lease_outlasting_timeout_and_bounded_recovery(monkeypatch):
    base_env = {
        "TABLE_NAME": "froop-dev",
        "MATCH_QUEUE_URL": "https://sqs.us-east-1.amazonaws.com/123456789012/match",
        "RENDER_QUEUE_URL": "https://sqs.us-east-1.amazonaws.com/123456789012/render",
        "BEDROCK_MODEL_MATCHER": "fixture",
    }
    for k, v in base_env.items():
        monkeypatch.setenv(k, v)

    cfg = MatcherConfig.from_env(_Context(remaining_ms=120_000))
    assert cfg.ranker == "bedrock"
    assert cfg.recovery_page_size == 100 and cfg.recovery_reserve_ms == 15_000
    assert cfg.max_input_tokens == 48_000 and cfg.max_output_tokens == 4_096

    monkeypatch.setenv("MATCHER_LEASE_SECONDS", "120")
    with pytest.raises(ValueError, match="outlast"):
        MatcherConfig.from_env(_Context(remaining_ms=120_000))
    monkeypatch.setenv("MATCHER_LEASE_SECONDS", "180")

    monkeypatch.setenv("MATCHER_RECOVERY_LEASE_SECONDS", "120")
    with pytest.raises(ValueError, match="outlast"):
        MatcherConfig.from_env(_Context(remaining_ms=120_000))
    monkeypatch.setenv("MATCHER_RECOVERY_LEASE_SECONDS", "180")

    monkeypatch.setenv("MATCHER_RECOVERY_PAGE_SIZE", "101")
    with pytest.raises(ValueError, match="100"):
        MatcherConfig.from_env(_Context())
    monkeypatch.setenv("MATCHER_RECOVERY_PAGE_SIZE", "100")

    monkeypatch.setenv("MATCHER_RECOVERY_RESERVE_MS", "5000")
    with pytest.raises(ValueError, match="15000"):
        MatcherConfig.from_env(_Context())


# 2. SQS batch entrypoint through Match creation + Render handoff + safe logs/EMF -----------------------

def test_sqs_batch_processes_match_to_render_queue_with_safe_logs_and_emf(db, queue, render_queue):
    subscribe(db, "alice", deliveryMode="daily")
    run(db, sqs=queue[0], queue_url=queue[1])
    msg_body = json.dumps(drain(queue)[0])
    ranker, bank = _ranker(db)
    cfg = _config(db[1], queue[1], render_queue[1])
    logs, metrics = [], []

    result = process_event(
        {"Records": [{"messageId": "m1", "body": msg_body}]},
        _Context(),
        config=cfg,
        dynamo=db[0],
        sqs=queue[0],
        bank=bank,
        ranker=ranker,
        clock=lambda: NOW,
        log=logs.append,
        emit=metrics.append,
    )
    assert result == {"batchItemFailures": []}
    assert read(db, match("alice", JOB))["docId"] == BANK["docId"]
    assert read(db, work("alice", "new:" + JOB))["state"] == "complete"
    assert len(_raw_bodies(render_queue)) == 1

    log_entry = json.loads(logs[0])
    assert log_entry["service"] == "matcher" and log_entry["requestId"] == "req-1"
    assert {k: log_entry[k] for k in ("component", "records", "failures", "matches", "rankerMode")} == {
        "component": "matcher", "records": 1, "failures": 0, "matches": 1, "rankerMode": "bedrock"}
    emfs = {next(k for k in line if k != "_aws" and k != "FunctionName"): line
            for line in map(json.loads, metrics)}
    assert emfs["RecordsProcessed"]["_aws"]["CloudWatchMetrics"][0]["Namespace"] == "Froop/Matcher"
    assert emfs["RecordsProcessed"]["RecordsProcessed"] == 1 and "FailedRecords" not in emfs


def test_jdm_t10_criterion_3_matches_metric_counts_new_matches_without_dimensions(db, queue, render_queue):
    subscribe(db, "alice", deliveryMode="daily")
    run(db, sqs=queue[0], queue_url=queue[1])
    ranker, bank = _ranker(db)
    metrics = []
    process_event(
        {"Records": [{"messageId": "m1", "body": json.dumps(drain(queue)[0])}]}, _Context(),
        config=_config(db[1], queue[1], render_queue[1]), dynamo=db[0], sqs=queue[0], bank=bank, ranker=ranker,
        clock=lambda: NOW, log=lambda _: None, emit=metrics.append)
    line, = [m for m in map(json.loads, metrics) if "Matches" in m]
    assert line["Matches"] == 1
    assert line["_aws"]["CloudWatchMetrics"][0]["Namespace"] == "Froop/Matcher"
    assert line["_aws"]["CloudWatchMetrics"][0]["Dimensions"] == [[]]


def test_jdm_t10_criterion_3_logs_use_the_shared_helper_and_drop_sensitive_fields():
    lines = []
    from handler import _log_json
    _log_json(lines.append, {"component": "matcher", "event": "x", "description": "secret posting text",
                             "note": "write to someone@example.com"}, request_id="r1")
    out = json.loads(lines[0])
    assert out["message"] == "x" and out["requestId"] == "r1" and out["droppedFields"] == 1
    assert "secret" not in lines[0] and "someone@" not in lines[0]


def test_jdm_t10_matcher_subscriber_sub_comes_from_a_canonical_key():
    from handler import _sub_of
    assert _sub_of("USER#alice") == "alice"
    assert _sub_of("USER#") is None and _sub_of("POSTING#x") is None


def test_lambda_handler_rejects_malformed_scheduled_event(monkeypatch):
    for k, v in {
        "TABLE_NAME": "froop-dev",
        "MATCH_QUEUE_URL": "https://sqs.us-east-1.amazonaws.com/123456789012/match",
        "RENDER_QUEUE_URL": "https://sqs.us-east-1.amazonaws.com/123456789012/render",
        "BEDROCK_MODEL_MATCHER": "fixture",
        "COST_CAP_USER_PER_HOUR": "1000000",
        "COST_CAP_PLATFORM_PER_HOUR": "5000000",
        "COST_CAP_PLATFORM_PER_DAY": "1500000",
    }.items():
        monkeypatch.setenv(k, v)
    monkeypatch.setattr("handler._from_env", lambda cfg: {"dynamo": None, "sqs": None, "bank": None, "ranker": None})
    with pytest.raises(ValueError, match="scheduled"):
        lambda_handler({"unexpected": True}, _Context())


# 3. Fenced RecoveryCheckpoint cursor, reserve stop, malformed cursor, and fanout/render recovery ------

def test_recovery_sweep_resumes_cursor_clears_on_finish_and_recovers_render_and_fanout(db, queue, render_queue):
    subscribe(db, "alice", deliveryMode="daily")
    ranker, bank = _ranker(db, clock_fn=lambda: 100)
    # Seed: 1) PendingDiscovery row, 2) waiting_bank work, 3) render_pending work (with existing Match).
    parked(db, "alice", "waiting_bank", sourceId=JOBICY_SOURCE_ID)
    render_work = parked(
        db,
        "bob",
        "render_pending",
        reason="new_match",
        sourceId=JOBICY_SOURCE_ID,
        docId="doc-bob",
        postingKey=JOB,
        requestId="new:" + JOB,
        generation=1,
        renderPayload=json.dumps({
            "schemaVersion": 1,
            "sub": "bob",
            "postingKey": JOB,
            "docId": "doc-bob",
            "requestId": "new:" + JOB,
            "generation": 1,
            "reason": "new_match",
            "rankedExperiences": [],
            "rankedProjects": [],
            "skills": [],
        }),
    )
    db[0].put_item(
        TableName=db[1],
        Item=_encode({
            **match("bob", JOB),
            "itemType": "Match",
            "postingKey": JOB,
            "requestId": "new:" + JOB,
            "generation": 1,
            "deliveryMode": "daily",
            "renderStatus": "pending",
        }),
    )

    cfg = _config(db[1], queue[1], render_queue[1], recovery_page_size=2, recovery_max_pages=1)
    logs, metrics = [], []

    # First tick stops after 1 page (`max_pages=1`), persisting cursor and releasing leaseUntil=now.
    first = process_event(
        {"schemaVersion": 1, "task": "matcher_recovery"},
        _Context(request_id="run-1"),
        config=cfg,
        dynamo=db[0],
        sqs=queue[0],
        bank=bank,
        ranker=ranker,
        clock=lambda: 100,
        log=logs.append,
        emit=metrics.append,
    )
    assert first == {"status": "partial", "pages": 1}
    cp1 = read(db, recovery_checkpoint())
    assert cp1["leaseGeneration"] == 1 and cp1["leaseUntil"] == 100
    assert set(cp1["lastEvaluatedKey"]) == {"PK", "SK"}

    # Finish remaining pages with higher max_pages.
    cfg_full = _config(db[1], queue[1], render_queue[1], recovery_page_size=2, recovery_max_pages=50)
    second = process_event(
        {"schemaVersion": 1, "task": "matcher_recovery"},
        _Context(request_id="run-2"),
        config=cfg_full,
        dynamo=db[0],
        sqs=queue[0],
        bank=bank,
        ranker=ranker,
        clock=lambda: 150,
        log=logs.append,
        emit=metrics.append,
    )
    assert second["status"] == "complete"
    cp2 = read(db, recovery_checkpoint())
    assert "lastEvaluatedKey" not in cp2 and "sweepStartedAt" not in cp2
    assert cp2["lastSweepCompletedAt"] == 150 and cp2["leaseGeneration"] == 2

    # Both render_pending delivery AND PendingDiscovery fanout completed cleanly.
    assert read(db, MARK) is None
    assert read(db, render_work)["state"] == "complete"
    assert len(_raw_bodies(render_queue)) == 1
    assert len(drain(queue)) >= 1


def test_recovery_sweep_skips_when_lease_held_and_clears_malformed_cursor(db, queue, render_queue):
    ranker, bank = _ranker(db)
    cfg = _config(db[1], queue[1], render_queue[1])

    # Active lease prevents concurrent sweep from scanning.
    db[0].put_item(
        TableName=db[1],
        Item=_encode({
            **recovery_checkpoint(),
            "itemType": "RecoveryCheckpoint",
            "leaseOwner": "other-worker",
            "leaseUntil": 200,
            "leaseGeneration": 4,
            "lastEvaluatedKey": "corrupted-not-a-map",
        }),
    )
    with patch.object(db[0], "scan", side_effect=AssertionError("must not scan while lease held")):
        held = process_event(
            {"schemaVersion": 1, "task": "matcher_recovery"},
            _Context(request_id="run-concurrent"),
            config=cfg,
            dynamo=db[0],
            sqs=queue[0],
            bank=bank,
            ranker=ranker,
            clock=lambda: 199,
        )
    assert held == {"status": "lease_held"}

    # Once lease expires (now == 200), malformed cursor is logged without key values and cleared cleanly.
    logs = []
    res = process_event(
        {"schemaVersion": 1, "task": "matcher_recovery"},
        _Context(request_id="run-recover"),
        config=cfg,
        dynamo=db[0],
        sqs=queue[0],
        bank=bank,
        ranker=ranker,
        clock=lambda: 200,
        log=logs.append,
    )
    assert res["status"] == "complete"
    events = [json.loads(line) for line in logs]
    assert any(e["component"] == "matcher_recovery" and e["message"] == "invalid_recovery_cursor" for e in events)
    assert all("corrupted" not in line for line in logs)


@pytest.mark.parametrize("receipt_at,expected_calls", [
    (None, 1),
    ("2025-12-02T00:00:00Z", 1),
    ("2025-12-03T00:00:00Z", 0),
])
def test_recovery_sweep_stops_before_checkpoint_reserve_and_checks_enrollment_receipt(
        db, queue, render_queue, receipt_at, expected_calls):
    subscribe(db, "alice", deliveryMode="daily")
    from froop_keys import subscription as sub_key_fn

    sub_item = {
        **sub_key_fn("alice", JOBICY_SOURCE_ID),
        "itemType": "Subscription",
        "sourceId": JOBICY_SOURCE_ID,
        "createdAt": "2025-12-03T00:00:00Z",
    }
    db[0].put_item(TableName=db[1], Item=_encode(sub_item))
    if receipt_at is not None:
        receipt = {**work("alice", "backfill:" + JOBICY_SOURCE_ID), "itemType": "Work",
                   "workType": "subscription_backfill", "state": "complete",
                   "subscriptionCreatedAt": receipt_at}
        db[0].put_item(TableName=db[1], Item=_encode(receipt))
    ranker, bank = _ranker(db)
    cfg = _config(db[1], queue[1], render_queue[1], recovery_reserve_ms=15_000, recovery_max_pages=20)
    backfill_calls = []

    def fake_backfill(client, table, sub, created_at, *, clock=None):
        backfill_calls.append((sub, created_at))

    partial = process_event(
        {"schemaVersion": 1, "task": "matcher_recovery"},
        _Context(request_id="with-time"),
        config=cfg,
        dynamo=db[0],
        sqs=queue[0],
        bank=bank,
        ranker=ranker,
        clock=lambda: 100,
        backfill_fn=fake_backfill,
    )
    assert partial["status"] == "complete"
    assert backfill_calls == [("alice", "2025-12-03T00:00:00Z")] * expected_calls

    # Explicit remaining_ms <= reserve_ms stops before scanning any pages and releases lease.
    low_ctx = _Context(remaining_ms=14_999)
    with patch.object(db[0], "scan", side_effect=AssertionError("must not scan inside reserve")):
        stopped = process_event(
            {"schemaVersion": 1, "task": "matcher_recovery"},
            low_ctx,
            config=cfg,
            dynamo=db[0],
            sqs=queue[0],
            bank=bank,
            ranker=ranker,
            clock=lambda: 200,
        )
    assert stopped == {"status": "partial", "pages": 0}
    assert read(db, recovery_checkpoint())["leaseUntil"] == 200


def test_scheduled_enrollment_sends_committed_work_once(db, queue, render_queue):
    # An established baseline posting has no pending-discovery event.
    db[0].delete_item(TableName=db[1], Key=_encode(MARK))
    enroll(db, deliveryMode="instant")
    ranker, bank = _ranker(db)
    config = _config(db[1], queue[1], render_queue[1])

    def invoke(event):
        return process_event(event, _Context(), config=config, dynamo=db[0], sqs=queue[0],
                             bank=bank, ranker=ranker, clock=lambda: NOW)

    sweep = {"schemaVersion": 1, "task": "matcher_recovery"}
    invoke(sweep)
    receipt = read(db, work("alice", "backfill:" + JOBICY_SOURCE_ID))
    assert receipt["postingKeys"] == [JOB]
    assert read(db, work("alice", "new:" + JOB))["discoveryOrigin"] == "subscription_backfill"

    # The next sweep sees the committed Work and dispatches its reference.
    invoke(sweep)
    refs = drain(queue)
    assert refs == [{"schemaVersion": 1, "sub": "alice", "workId": "new:" + JOB}]
    delivery = {"Records": [{"messageId": "m1", "body": json.dumps(refs[0])}]}
    assert invoke(delivery) == {"batchItemFailures": []}
    saved = read(db, match("alice", JOB))
    assert saved["deliveryMode"] == "daily"
    assert invoke(delivery) == {"batchItemFailures": []}
    invoke(sweep)
    assert read(db, match("alice", JOB)) == saved
    assert not drain(queue)
    assert len(_raw_bodies(render_queue)) == 1


def test_recovery_sweep_stops_when_fence_is_lost(db, queue, render_queue):
    ranker, bank = _ranker(db)
    cfg = _config(db[1], queue[1], render_queue[1], recovery_page_size=2, recovery_max_pages=5)
    real_update = db[0].update_item
    call_count = 0

    def fail_on_save(**kwargs):
        nonlocal call_count
        call_count += 1
        if call_count == 2:
            raise ClientError({"Error": {"Code": "ConditionalCheckFailedException"}}, "UpdateItem")
        return real_update(**kwargs)

    with patch.object(db[0], "update_item", side_effect=fail_on_save):
        res = process_event(
            {"schemaVersion": 1, "task": "matcher_recovery"},
            _Context(request_id="stale-run"),
            config=cfg,
            dynamo=db[0],
            sqs=queue[0],
            bank=bank,
            ranker=ranker,
            clock=lambda: 300,
        )
    assert res == {"status": "fence_lost", "pages": 1}


def test_default_token_limits_accept_realistic_byte_fallback_jobicy_payload(db, queue, render_queue, monkeypatch):
    from froop_keys import posting

    for k, v in {
        "TABLE_NAME": db[1],
        "MATCH_QUEUE_URL": queue[1],
        "RENDER_QUEUE_URL": render_queue[1],
        "BEDROCK_MODEL_MATCHER": "fixture",
    }.items():
        monkeypatch.setenv(k, v)
    cfg = MatcherConfig.from_env(_Context())

    subscribe(db, "alice", deliveryMode="daily")
    db[0].update_item(
        TableName=db[1],
        Key=_encode(posting(JOB)),
        UpdateExpression="SET description = :d",
        ExpressionAttributeValues=_encode({":d": "Distributed systems engineering " * 400}),
    )
    run(db, sqs=queue[0], queue_url=queue[1])
    msg_body = json.dumps(drain(queue)[0])

    ranker, bank = _ranker(db)
    ranker.limits = Limits("fixture", cfg.max_input_tokens, cfg.max_output_tokens)
    ranker.budget = Budget(
        db[0],
        db[1],
        caps=Caps(1_000_000, 5_000_000, 1_500_000),
        region="us-east-1",
        model_id="fixture",
        caller="matcher",
        pricing_version="v1",
        pricing=Pricing("v1", {("us-east-1", "fixture"): ModelPrice(35, 140)}),
    )
    ranker.bedrock.count_tokens.side_effect = ClientError(
        {"Error": {"Code": "ValidationException"}},
        "CountTokens",
    )

    result = process_event(
        {"Records": [{"messageId": "m1", "body": msg_body}]},
        _Context(),
        config=cfg,
        dynamo=db[0],
        sqs=queue[0],
        bank=bank,
        ranker=ranker,
        clock=lambda: NOW,
    )
    assert result == {"batchItemFailures": []}
    assert read(db, match("alice", JOB))["docId"] == BANK["docId"]
    assert read(db, work("alice", "new:" + JOB))["state"] == "complete"
    assert len(_raw_bodies(render_queue)) == 1


def test_jdm_t14_c1_matcher_ranker_env_validation(monkeypatch):
    for k, v in {
        "TABLE_NAME": "froop-dev",
        "UPLOADS_BUCKET": "unused",
        "MATCH_QUEUE_URL": "https://sqs.us-east-1.amazonaws.com/123456789012/match",
        "RENDER_QUEUE_URL": "https://sqs.us-east-1.amazonaws.com/123456789012/render",
        "BEDROCK_MODEL_MATCHER": "fixture",
        "MATCHER_MAX_INPUT_TOKENS": "48000",
        "MATCHER_MAX_OUTPUT_TOKENS": "4096",
    }.items():
        monkeypatch.setenv(k, v)

    assert MatcherConfig.from_env(_Context()).ranker == "bedrock"
    monkeypatch.setenv("MATCHER_RANKER", "lexical")
    assert MatcherConfig.from_env(_Context()).ranker == "lexical"
    assert MatcherRanker.from_env().ranker_mode == "lexical"
    # Only the variables Terraform sets (infra/modules/ingestion/matcher.tf): the model comes from
    # BEDROCK_MODEL_MATCHER, the same name MatcherConfig reads.
    assert MatcherRanker.from_env().limits.model == "fixture"

    for bad in ("external", "", "BM25"):
        monkeypatch.setenv("MATCHER_RANKER", bad)
        with pytest.raises(ValueError, match="MATCHER_RANKER"):
            MatcherConfig.from_env(_Context())
        with pytest.raises(ValueError, match="MATCHER_RANKER"):
            MatcherRanker.from_env()
