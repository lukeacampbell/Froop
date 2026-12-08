"""JDM-T14 (JDM-017 Option A): offline unit tests for deterministic lexical BM25 fallback."""
import json
from pathlib import Path
import time
from unittest.mock import Mock

import boto3

from bank_ranking import candidates
from contracts.jdm_i03 import validate_render_payload
from experience_bank import ExperienceBank
from experience_bank.testing import seed_bank
from froop_keys import match, posting, work
from froop_logging import Logger
from handler import MatcherConfig, process_event
from jobicy_postings import _encode
from lexical_ranking import LEXICAL_VERSION, lexical_rank, score_candidates, tokenize
from rank_work import Limits, MatcherRanker
from ranking_lease import claim_match_message
from test_bank_ranking import BANK, reply
from test_discovery_fanout import JOB, db, read, run, subscribe
from test_handler import _Context
from test_jobicy_postings import NOW
from test_match_dispatch import drain, queue
from test_ranking_lease import body, claim
from test_render_handoff import _raw_bodies, render_queue

BANKS_DIR = Path(__file__).resolve().parents[2] / "libs" / "experience_bank" / "contracts" / "banks"


def _flatten_bank(bank_doc):
    items = []
    if bank_doc.get("header"):
        items.append({
            "itemType": "HeaderBlock",
            "itemId": bank_doc["header"]["itemId"],
            "position": 0,
            "source": bank_doc["header"]["source"],
            "text": bank_doc["header"]["text"],
        })
    for section_list in bank_doc.get("sections", {}).values():
        for sec in section_list:
            items.append({
                "itemType": "Section",
                "itemId": sec["itemId"],
                "category": sec["category"],
                "position": sec["position"],
                "heading": sec["heading"],
            })
            for bullet in sec.get("bullets", []):
                items.append({
                    "itemType": "Bullet",
                    "itemId": bullet["itemId"],
                    "sectionId": sec["itemId"],
                    "position": bullet["position"],
                    "source": bullet["source"],
                    "text": bullet["text"],
                })

            def add_entry(entry, parent_id=None):
                row = {
                    "itemType": "Entry",
                    "itemId": entry["itemId"],
                    "sectionId": sec["itemId"],
                    "entryType": entry["entryType"],
                    "position": entry["position"],
                    "fields": entry["fields"],
                }
                if parent_id:
                    row["parentEntryId"] = parent_id
                items.append(row)
                for bullet in entry.get("bullets", []):
                    items.append({
                        "itemType": "Bullet",
                        "itemId": bullet["itemId"],
                        "sectionId": sec["itemId"],
                        "entryId": entry["itemId"],
                        "position": bullet["position"],
                        "source": bullet["source"],
                        "text": bullet["text"],
                    })
                for sub_entry in entry.get("subEntries", []):
                    add_entry(sub_entry, entry["itemId"])

            for entry in sec.get("entries", []):
                add_entry(entry)
            for cat in sec.get("skillCategories", []):
                items.append({
                    "itemType": "SkillCategory",
                    "itemId": cat["itemId"],
                    "sectionId": sec["itemId"],
                    "position": cat["position"],
                    "name": cat["name"],
                })
                for skill in cat.get("skills", []):
                    items.append({
                        "itemType": "Skill",
                        "itemId": skill["itemId"],
                        "sectionId": sec["itemId"],
                        "skillCategoryId": cat["itemId"],
                        "position": skill["position"],
                        "source": skill["source"],
                        "text": skill["text"],
                    })
    return items


def _lexical_ranker(db, *, doc_id=BANK["docId"], items=None, limits=None):
    client, table = db
    table_res = boto3.resource("dynamodb", region_name="us-east-1").Table(table)
    seed_bank(table_res, "alice", doc_id, items=items)
    bank = ExperienceBank(table_res, None, "unused")
    budget = Mock()
    bedrock = Mock()
    metrics = []
    logs = []
    ranker = MatcherRanker(
        client,
        table,
        bank,
        budget,
        bedrock,
        limits or Limits("fixture", 48_000, 4_096),
        clock=lambda: NOW,
        ranker_mode="lexical",
        metric=lambda name, value, **kw: metrics.append((name, value, kw)),
        log=Logger("matcher", out=logs.append),
    )
    return ranker, bank, budget, bedrock, metrics, logs


def test_jdm_t14_c2_scores_all_candidates_deterministically_and_passes_jdm_i03():
    post = {"title": "Python SQL Backend Intern", "description": "Build SQL APIs in Python with Flask."}
    for name in ("clean.json", "other_template.json", "long.json"):
        bank = json.loads((BANKS_DIR / name).read_text(encoding="utf-8"))
        rows = candidates(bank)
        first = score_candidates(post, rows)
        second = score_candidates(post, rows)
        assert first == second
        assert set(first) == set(rows)
        assert all(isinstance(score, float) and 0.0 <= score <= 1.0 for score in first.values())

        ranked = lexical_rank(post, rows)
        assert ranked == lexical_rank(post, rows)
        payload = dict(
            ranked,
            schemaVersion=1,
            sub="alice",
            postingKey="jobicy.1",
            docId=bank["docId"],
            requestId="new:jobicy.1",
            generation=1,
            reason="new_match",
        )
        validate_render_payload(json.dumps(payload, separators=(",", ":"), ensure_ascii=False))


def test_jdm_t14_c3_lexical_mode_makes_no_bedrock_or_budget_calls(db, queue, render_queue):
    subscribe(db, "alice", deliveryMode="daily")
    run(db, sqs=queue[0], queue_url=queue[1])
    msg_body = json.dumps(drain(queue)[0])
    ranker, bank, budget, bedrock, _, _ = _lexical_ranker(db)
    cfg = MatcherConfig(table_name=db[1], match_queue_url=queue[1], render_queue_url=render_queue[1],
                        model_id="fixture", ranker="lexical")

    result = process_event(
        {"Records": [{"messageId": "m1", "body": msg_body}]},
        _Context(),
        config=cfg,
        dynamo=db[0],
        sqs=queue[0],
        bank=bank,
        ranker=ranker,
        clock=lambda: NOW,
        log=lambda _: None,
        emit=lambda _: None,
    )
    assert result == {"batchItemFailures": []}
    budget.estimate_micro_usd.assert_not_called()
    budget.reserve.assert_not_called()
    bedrock.count_tokens.assert_not_called()
    bedrock.converse.assert_not_called()
    assert read(db, match("alice", JOB))["docId"] == BANK["docId"]
    assert read(db, work("alice", "new:" + JOB))["rankingVersion"] == LEXICAL_VERSION
    bodies = _raw_bodies(render_queue)
    assert len(bodies) == 1
    validate_render_payload(bodies[0])


def test_jdm_t14_c4_switching_modes_never_reuses_other_versions_cache(db, body):
    subscribe(db, "alice", deliveryMode="daily")
    ranker, bank, budget, bedrock, _, _ = _lexical_ranker(db)
    budget.estimate_micro_usd.return_value = 100
    budget.reserve.return_value = {"status": "reserved"}
    bedrock.count_tokens.return_value = {"inputTokens": 120}
    bedrock.converse.side_effect = reply

    def _claim(now):
        return claim_match_message(*db, body, clock=lambda: now, lease_seconds=30, max_attempts=5)

    lex_res = ranker.rank(_claim(NOW))
    assert lex_res is not None
    assert read(db, work("alice", "new:" + JOB))["rankingVersion"] == "lexical_v1"
    assert bedrock.converse.call_count == 0

    bedrock_ranker = MatcherRanker(
        db[0], db[1], bank, budget, bedrock, Limits("fixture", 48_000, 4_096),
        clock=lambda: NOW + 31, ranker_mode="bedrock",
    )
    bed_res = bedrock_ranker.rank(_claim(NOW + 31))
    assert bed_res is not None
    assert bedrock.converse.call_count == 1
    assert read(db, work("alice", "new:" + JOB))["rankingVersion"] == "ranking_v1"

    bedrock.converse.reset_mock()
    ranker.clock = lambda: NOW + 62
    relex_res = ranker.rank(_claim(NOW + 62))
    assert relex_res is not None
    assert bedrock.converse.call_count == 0
    assert read(db, work("alice", "new:" + JOB))["rankingVersion"] == "lexical_v1"


def test_jdm_t14_c5_bm25_title_weight_normalization_aggregation_ties_and_special_tokens():
    assert tokenize("Senior C++, C# and Node.js Engineer.") == ["senior", "c++", "c#", "node.js", "engineer"]
    bank = {
        "sections": {
            "experience": [{
                "itemId": "sec-exp",
                "bullets": [],
                "entries": [
                    {
                        "itemId": "role-a",
                        "fields": {"topLeft": {"text": "Systems Developer"}},
                        "bullets": [
                            {"itemId": "b-match", "text": "Built C++ services for Node.js microservices"},
                            {"itemId": "b-unrel", "text": "Organized weekly volunteer book club"},
                        ],
                    },
                    {
                        "itemId": "role-title-match",
                        "fields": {"topLeft": {"text": "Rust Intern"}},
                        "bullets": [
                            {"itemId": "b-other", "text": "Maintained office spreadsheet"},
                        ],
                    },
                ],
            }],
            "projects": [{
                "itemId": "sec-proj",
                "bullets": [],
                "entries": [
                    {
                        "itemId": "proj-a",
                        "fields": {"left": {"text": "Toy App"}},
                        "bullets": [
                            {"itemId": "pb-tie-b", "text": "Wrote C# service"},
                            {"itemId": "pb-tie-a", "text": "Wrote C# service"},
                        ],
                    },
                ],
            }],
            "technical_skills": [{
                "itemId": "sec-skills",
                "skillCategories": [
                    {
                        "itemId": "cat-lang",
                        "name": {"text": "Languages"},
                        "skills": [
                            {"itemId": "sk-cpp", "text": "C++"},
                            {"itemId": "sk-unrel", "text": "Photoshop"},
                        ],
                    },
                    {
                        "itemId": "cat-tools",
                        "name": {"text": "Tools"},
                        "skills": [{"itemId": "sk-figma", "text": "Figma"}],
                    },
                ],
            }],
        },
    }
    rows = candidates(bank)
    post = {"title": "Rust", "description": "Use C++ and Node.js with C# tools."}
    scores = score_candidates(post, rows)

    assert scores["b-match"] > scores["b-unrel"] == 0.0
    assert scores["role-a"] == scores["b-match"]
    assert scores["proj-a"] == scores["pb-tie-a"] == scores["pb-tie-b"] > 0.0
    assert scores["cat-lang"] == scores["sk-cpp"] > 0.0
    # Generic category heading "Tools" does not inflate when none of its skills match.
    assert scores["cat-tools"] == scores["sk-figma"] == 0.0
    # "Rust" appears in the title (2x) while "service" does not; single-word title match scores higher than a matched single-occurrence description term.
    assert scores["role-title-match"] > scores["pb-tie-a"]

    ranked = lexical_rank(post, rows)
    proj_bullets = next(p["rankedBullets"] for p in ranked["rankedProjects"] if p["projectId"] == "proj-a")
    assert [b["bulletId"] for b in proj_bullets] == ["pb-tie-a", "pb-tie-b"]


def test_jdm_t14_c6_realistic_15kb_job_and_long_tex_rank_within_one_second_no_size_parking(db, queue, body):
    long_bank = json.loads((BANKS_DIR / "long.json").read_text(encoding="utf-8"))
    flat_items = _flatten_bank(long_bank)
    long_desc = (
        "Build distributed Python backend services, SQL pipelines, Kubernetes telemetry, "
        "and REST APIs for platform engineering teams. " * 130
    )
    assert len(long_desc.encode("utf-8")) >= 15_000

    subscribe(db, "alice", deliveryMode="daily")
    db[0].update_item(
        TableName=db[1],
        Key=_encode(posting(JOB)),
        UpdateExpression="SET description = :d",
        ExpressionAttributeValues=_encode({":d": long_desc}),
    )
    # Intentionally tiny input limit to prove lexical mode skips Bedrock size limits.
    ranker, _, budget, bedrock, _, _ = _lexical_ranker(
        db, doc_id=long_bank["docId"], items=flat_items, limits=Limits("fixture", 100, 50),
    )
    lease = claim(db, body, NOW)

    t0 = time.perf_counter()
    result = ranker.rank(lease)
    elapsed = time.perf_counter() - t0

    assert elapsed < 1.0
    assert result is not None
    assert result["docId"] == long_bank["docId"]
    validate_render_payload(json.dumps(result, separators=(",", ":"), ensure_ascii=False))
    work_row = read(db, work("alice", "new:" + JOB))
    assert work_row["rankingVersion"] == LEXICAL_VERSION
    assert "errorCode" not in work_row
    bedrock.count_tokens.assert_not_called()
    bedrock.converse.assert_not_called()
    budget.reserve.assert_not_called()


def test_jdm_t14_c7_logs_carry_ranker_mode_safely_and_emit_lexical_rankings_metric(db, queue, render_queue):
    subscribe(db, "alice", deliveryMode="daily")
    db[0].update_item(
        TableName=db[1],
        Key=_encode(posting(JOB)),
        UpdateExpression="SET description = :d",
        ExpressionAttributeValues=_encode({":d": "secret job description token xyzzy with Python"}),
    )
    run(db, sqs=queue[0], queue_url=queue[1])
    msg_body = json.dumps(drain(queue)[0])

    ranker, bank, _, _, _, ranker_logs = _lexical_ranker(db)
    emitted = []
    ranker.metric = lambda name, value, **kw: emitted.append((name, value, kw))
    handler_logs = []
    cfg = MatcherConfig(table_name=db[1], match_queue_url=queue[1], render_queue_url=render_queue[1],
                        model_id="fixture", ranker="lexical")

    # Exercise default emit_metric EMF formatting directly too.
    from froop_logging import emf_line
    stdout_emf = emf_line("LexicalRankings", 1, namespace="Froop/Matcher", unit="Count")
    assert stdout_emf["_aws"]["CloudWatchMetrics"][0]["Namespace"] == "Froop/Matcher"
    assert stdout_emf["_aws"]["CloudWatchMetrics"][0]["Dimensions"] == [[]]
    assert stdout_emf["LexicalRankings"] == 1

    res = process_event(
        {"Records": [{"messageId": "m1", "body": msg_body}]},
        _Context(),
        config=cfg,
        dynamo=db[0],
        sqs=queue[0],
        bank=bank,
        ranker=ranker,
        clock=lambda: NOW,
        log=handler_logs.append,
        emit=lambda _: None,
    )
    assert res == {"batchItemFailures": []}
    # JDM-T10 (#120) also emits WorkAgeSeconds from the ranker; this criterion checks LexicalRankings.
    assert [e for e in emitted if e[0] == "LexicalRankings"] == [("LexicalRankings", 1, {"namespace": "Froop/Matcher", "unit": "Count"})]
    assert len(ranker_logs) == 1
    rlog = json.loads(ranker_logs[0])
    hlog = json.loads(handler_logs[0])
    assert rlog["rankerMode"] == "lexical"
    assert hlog["rankerMode"] == "lexical"
    combined = "\n".join(ranker_logs + handler_logs)
    for secret in ("xyzzy", "secret job description", "Cut report time", "alex@example.com"):
        assert secret not in combined
