"""JDM-T06 model contract and fenced DynamoDB checkpoints."""
import json
from pathlib import Path
from unittest.mock import Mock

import boto3
import pytest
from botocore.exceptions import ClientError

from bank_ranking import InvalidRanking, candidates, validated_ranking
from experience_bank import ExperienceBank
from froop_budget import Budget, Caps, ModelPrice, Pricing
from experience_bank.testing import seed_bank
from froop_keys import work
from froop_logging import Logger
from rank_work import Limits, MatcherRanker
from test_discovery_fanout import db, read, subscribe
from test_jobicy_postings import NOW
from test_match_dispatch import drain, queue, recover
from test_ranking_lease import body, claim

BANK = json.loads((Path(__file__).resolve().parents[2] / "libs/experience_bank/contracts/banks/clean.json").read_text(encoding="utf-8"))


def response(scores):
    return {"stopReason": "tool_use", "output": {"message": {"content": [
        {"toolUse": {"name": "record_scores", "input": {"scores": scores}}}]}}}


def test_direct_section_bullets_use_the_original_section_and_stable_order():
    path = Path(__file__).resolve().parents[2] / "libs/experience_bank/contracts/banks/other_template.json"
    bank = json.loads(path.read_text(encoding="utf-8"))
    rows = candidates(bank)
    expected = {}
    for category in ("experience", "projects"):
        for section in bank["sections"].get(category, []):
            for bullet in section["bullets"]:
                expected[bullet["itemId"]] = section["itemId"]
    assert expected
    assert {i: row["parent"] for i, row in rows.items() if row["kind"] == "section_bullet"} == expected
    scores = [{"id": i, "parent": row["parent"], "score": 0.5} for i, row in reversed(rows.items())]
    assert validated_ranking(response(scores), rows)["rankedSectionBullets"] == [
        {"bulletId": i, "score": 0.5} for i in sorted(expected)]
    next(row for row in scores if row["id"] in expected)["parent"] = ""
    with pytest.raises(InvalidRanking):
        validated_ranking(response(scores), rows)


def reply(**args):
    data = json.loads(args["messages"][0]["content"][0]["text"])
    return response([{"id": row["id"], "parent": row["parent"], "score": 0.5} for row in data["candidates"]])


@pytest.fixture
def setup(db, body):
    table = boto3.resource("dynamodb", region_name="us-east-1").Table(db[1])
    seed_bank(table, "alice", BANK["docId"])
    bank = ExperienceBank(table, None, "unused")

    budget = Budget(*db, caps=Caps(5000, 5000, 5000), region="us-east-1", model_id="fixture",
                    caller="matcher", pricing_version="v1",
                    pricing=Pricing("v1", {("us-east-1", "fixture"): ModelPrice(100, 200)}))
    runtime = Mock()
    runtime.count_tokens.return_value = {"inputTokens": 100}
    runtime.converse.side_effect = reply
    return MatcherRanker(*db, bank, Mock(wraps=budget), runtime, Limits("fixture", 200, 500),
                         clock=lambda: NOW), claim(db, body, NOW)


def test_valid_result_reused_after_takeover(db, body, setup):
    ranker, lease = setup
    result = ranker.rank(lease)
    assert result["docId"] == BANK["docId"]
    assert result["rankedExperiences"] and result["rankedProjects"] and result["skills"]
    roles = [r["roleId"] for r in result["rankedExperiences"]]
    assert roles == sorted(roles)
    prompt = ranker.bedrock.converse.call_args.kwargs["messages"][0]["content"][0]["text"]
    assert "alex@example.com" not in prompt and "source" not in json.loads(prompt)["candidates"][0]
    assert ranker.budget.reserve.call_args.args[2] == 110
    ranker.clock = lambda: NOW + 31
    assert ranker.rank(claim(db, body, NOW + 31)) == result
    assert ranker.bedrock.converse.call_count == ranker.budget.reserve.call_count == 1


@pytest.mark.parametrize("change", [
    {"id": "invented"}, {"parent": "wrong"}, {"score": float("nan")}, {"score": 2},
    {"score": True}, {"text": "rewrite"},
])
def test_invalid_rows(change):
    row = {"id": "a", "parent": "", "score": 1}
    with pytest.raises(InvalidRanking):
        validated_ranking(response([{**row, **change}]), {"a": {"parent": "", "kind": "role"}})


@pytest.mark.parametrize("scores", [[], [{"id": "a", "parent": "", "score": 0}] * 2])
def test_requires_each_candidate_once(scores):
    with pytest.raises(InvalidRanking):
        validated_ranking(response(scores), {"a": {"parent": "", "kind": "role"}})


def test_replaced_bank_reenters_queue_and_ranks_current_doc(db, setup, queue):
    ranker, lease = setup
    def switch(**args):
        seed_bank(ranker.bank.table, "alice", "replacement")
        return reply(**args)
    ranker.bedrock.converse.side_effect = switch
    assert ranker.rank(lease) is None
    row = read(db, work(lease.sub, lease.work_id))
    assert row["state"] == "pending" and "renderPayload" not in row and "matchQueueSentAt" not in row
    assert row["attemptCount"] == 0 and row["leaseGeneration"] == lease.lease_generation
    recover(db, queue)
    message, = drain(queue)
    ranker.bedrock.converse.side_effect = reply
    result = ranker.rank(claim(db, json.dumps(message), NOW))
    assert result["docId"] == "replacement"
    assert json.loads(read(db, work(lease.sub, lease.work_id))["renderPayload"]) == result


def test_rejected_output_gets_one_fresh_reservation(db, setup):
    ranker, lease = setup
    ranker.bedrock.converse.side_effect = lambda **args: response([])
    assert ranker.rank(lease) is None
    assert read(db, work(lease.sub, lease.work_id))["errorCode"] == "invalid_ranking"
    ids = [call.args[1] for call in ranker.budget.reserve.call_args_list]
    assert len(set(ids)) == ranker.bedrock.converse.call_count == 2


def test_jdm_t10_criterion_3_invalid_output_and_work_age_metrics_and_safe_log(db, setup):
    ranker, lease = setup
    ranker.metric, lines = Mock(), []
    ranker.log = Logger("matcher", out=lines.append)
    ranker.bedrock.converse.side_effect = lambda **args: response([])
    assert ranker.rank(lease) is None
    names = [call.args[0] for call in ranker.metric.call_args_list]
    assert names.count("InvalidRankingOutput") == 2 and names.count("WorkAgeSeconds") == 1
    age = next(c for c in ranker.metric.call_args_list if c.args[0] == "WorkAgeSeconds")
    assert age.args[1] >= 0 and age.kwargs == {"namespace": "Froop/Matcher", "unit": "Seconds"}
    logged = [json.loads(line) for line in lines]
    assert any(e["message"] == "invalid_ranking_output" for e in logged)
    assert any(e["message"] == "work_parked" and e["reason"] == "invalid_ranking" for e in logged)
    assert not any("alice@" in line or "description" in line for line in lines)


def test_jdm_t10_criterion_3_deferred_budget_logs_the_wait_and_spend_comes_from_the_budget(db, setup):
    ranker, lease = setup
    ranker.metric, lines = Mock(), []
    ranker.log = Logger("matcher", out=lines.append)
    ranker.budget.reserve.side_effect = None
    ranker.budget.reserve.return_value = {"status": "deferred", "nextAttemptAt": "2030-01-01T00:00:00Z"}
    assert ranker.rank(lease) is None
    parked = [json.loads(line) for line in lines if '"work_parked"' in line]
    assert parked and parked[-1]["state"] == "deferred_budget" and parked[-1]["reason"] == "spend_cap"
    assert "InvalidRankingOutput" not in [c.args[0] for c in ranker.metric.call_args_list]


@pytest.mark.parametrize("case,reason", [
    ("missing", "missing_bank"), ("filter", "filtered"), ("large", "ranking_input_too_large"),
    ("unknown", "unknown_price"), ("defer", "spend_cap"),
])
def test_no_inference(db, setup, case, reason):
    ranker, lease = setup
    if case == "missing":
        ranker.bank.get_bank = Mock(return_value={"docId": None})
    elif case == "filter":
        subscribe(db, "alice", titleIncludes=["teacher"])
    elif case == "large":
        ranker.bedrock.count_tokens.return_value = {"inputTokens": 201}
    elif case == "unknown":
        ranker.limits = Limits("unpriced", 200, 500)
    else:
        ranker.budget.reserve.return_value = {"status": "deferred", "nextAttemptAt": "2026-12-05T00:00:00Z"}
    assert ranker.rank(lease) is None
    row = read(db, work(lease.sub, lease.work_id))
    assert row["errorCode"] == reason
    if case in ("defer", "missing"):
        assert row["attemptCount"] == 0 and row["leaseGeneration"] == lease.lease_generation
    ranker.bedrock.converse.assert_not_called()


@pytest.mark.parametrize("error_code", ["ValidationException", "AccessDeniedException"])
def test_profile_without_token_count_reserves_for_complete_request(setup, error_code):
    ranker, lease = setup
    ranker.limits = Limits("fixture", 100_000, 500)
    ranker.bedrock.count_tokens.side_effect = ClientError(
        {"Error": {"Code": error_code}}, "CountTokens")
    assert ranker.rank(lease)["docId"] == BANK["docId"]
    sent = ranker.bedrock.converse.call_args.kwargs
    payload = {key: sent[key] for key in ("system", "messages", "toolConfig")}
    tokens = len(json.dumps(payload, ensure_ascii=False).encode("utf-8")) + 1000
    expected = ranker.budget.estimate_micro_usd("fixture", tokens, 500)
    assert ranker.budget.reserve.call_args.args[2] == expected


def test_jdm_t10_criterion_3_work_age_handles_a_float_clock_and_a_decimal_created_at(db, setup):
    # Live Lambda uses time.time() (a float), and DynamoDB returns createdAt as a Decimal.
    from decimal import Decimal
    ranker, lease = setup
    assert isinstance(ranker._read(work(lease.sub, lease.work_id))["createdAt"], Decimal)
    ranker.clock = lambda: float(NOW) + 0.75  # a float, still inside the lease
    ranker.metric = Mock()
    ranker.rank(lease)
    age = next(c for c in ranker.metric.call_args_list if c.args[0] == "WorkAgeSeconds")
    assert isinstance(age.args[1], int) and age.args[1] >= 0


def test_jdm_t05_criterion_3_actual_usage_is_logged_apart_from_the_reservation(db, setup):
    ranker, lease = setup
    ranker.metric, lines = Mock(), []
    ranker.log = Logger("matcher", out=lines.append)

    def with_usage(**args):
        return {**reply(**args), "usage": {"inputTokens": 87, "outputTokens": 42, "totalTokens": 129}}
    ranker.bedrock.converse.side_effect = with_usage
    assert ranker.rank(lease)["docId"] == BANK["docId"]
    metrics = {c.args[0]: (c.args[1], c.kwargs) for c in ranker.metric.call_args_list}
    assert metrics["BedrockInputTokens"] == (87, {"namespace": "Froop/Matcher", "unit": "Count"})
    assert metrics["BedrockOutputTokens"] == (42, {"namespace": "Froop/Matcher", "unit": "Count"})
    usage, = [json.loads(line) for line in lines if '"bedrock_usage"' in line]
    reserved = ranker.budget.reserve.call_args.args[2]
    assert (usage["inputTokens"], usage["outputTokens"], usage["reservedMicroUsd"]) == (87, 42, reserved)
    assert not any("alex@example.com" in line or "description" in line for line in lines)


def test_jdm_t05_criterion_3_a_reply_without_usage_still_ranks_and_reports_zero(setup):
    ranker, lease = setup
    ranker.metric = Mock()
    assert ranker.rank(lease)["docId"] == BANK["docId"]
    metrics = {c.args[0]: c.args[1] for c in ranker.metric.call_args_list}
    assert metrics["BedrockInputTokens"] == metrics["BedrockOutputTokens"] == 0
    assert ranker.budget.reserve.call_count == 1  # the reservation stays charged; usage never refunds it
