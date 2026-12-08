"""OPS-T16 criterion 4: the live limits check, against moto and a fake Lambda client."""
import json
import sys
from pathlib import Path
from unittest.mock import Mock

import boto3
import pytest
from moto import mock_aws

sys.path.insert(0, str(Path(__file__).resolve().parent))
import limits_live  # noqa: E402
from froop_keys.testing import create_table  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
BANK = json.loads(limits_live.DEFAULT_BANK.read_text(encoding="utf-8"))
POSTINGS = ROOT / "services/matcher/fixtures/limits"


def lambda_client(input_tokens, output_tokens=4096):
    client = Mock()
    client.get_function_configuration.return_value = {"Environment": {"Variables": {
        "BEDROCK_MODEL_MATCHER_RANK": "fixture", "MATCHER_MAX_INPUT_TOKENS": str(input_tokens),
        "MATCHER_MAX_OUTPUT_TOKENS": str(output_tokens), "MATCHER_RANKER": "lexical"}}}
    return client


@pytest.fixture
def table(monkeypatch):
    for name in ("AWS_PROFILE", "AWS_DEFAULT_PROFILE", "AWS_SESSION_TOKEN"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "testing")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "testing")
    with mock_aws():
        client = boto3.client("dynamodb", region_name="us-east-1")
        name = create_table(client)
        for n, kind in enumerate(("short", "typical", "typical", "long")):
            post = json.loads((POSTINGS / f"posting_{kind}.json").read_text(encoding="utf-8"))
            client.put_item(TableName=name, Item={"PK": {"S": f"POST#jobicy.{n}"}, "SK": {"S": "META"},
                                                  "itemType": {"S": "Posting"}, "title": {"S": post["title"]},
                                                  "description": {"S": post["description"]}})
        for n, code in enumerate(("ranking_input_too_large", "filtered", "filtered")):
            client.put_item(TableName=name, Item={"PK": {"S": "USER#s"}, "SK": {"S": f"WORK#new:jobicy.{n}"},
                                                  "itemType": {"S": "Work"}, "errorCode": {"S": code}})
        yield client, name


def test_ops_t16_criterion_4_reads_the_deployed_limits_and_counts_by_reason(table):
    client, name = table
    lam = lambda_client(48000)
    report = limits_live.size_report(lam, client, name, BANK)
    lam.get_function_configuration.assert_called_once_with(FunctionName="froop-dev-matcher")
    assert report["limits"] == {"input": 48000, "output": 4096, "overhead": 1000, "ranker": "lexical"}
    assert (report["postings"], report["overLimit"]) == (4, 0)
    assert report["recordedByReason"] == {"ranking_input_too_large": 1, "filtered": 2}
    assert report["recordedSizeRejections"] == 1
    assert limits_live.check(report, threshold=0.05) == []


def test_ops_t16_criterion_4_fails_when_typical_postings_exceed_the_deployed_bound(table):
    client, name = table
    # The old dev default: with the byte fallback, every realistic posting plus a bank is too large.
    report = limits_live.size_report(lambda_client(8000), client, name, BANK)
    assert report["overLimit"] == 4 and report["rate"] == 1.0
    problems = limits_live.check(report, threshold=0.05)
    assert len(problems) == 1 and "4 of 4 postings" in problems[0]


def test_ops_t16_criterion_4_output_holds_counts_only(table, capsys, monkeypatch):
    client, name = table
    monkeypatch.setattr(boto3, "client", lambda service, **kw: lambda_client(48000) if service == "lambda" else client)
    assert limits_live.main(["--table", name]) == 0
    out = capsys.readouterr().out
    assert "PASS sys-tc-12 size check" in out
    for text in ("<p>", "Example Remote Co", "jobicy.", "USER#"):
        assert text not in out


def test_ops_t16_the_live_bound_matches_the_matcher_byte_fallback():
    # Same arithmetic as rank_work._rank_with_bedrock's denied-CountTokens branch.
    post = json.loads((POSTINGS / "posting_typical.json").read_text(encoding="utf-8"))
    ranking = limits_live._bank_ranking()
    rows = ranking.candidates(BANK)
    limits = {"model": "fixture", "output": 4096, "overhead": 1000}
    args = ranking.request("fixture", 4096, post, rows)
    expected = len(json.dumps({k: args[k] for k in ("system", "messages", "toolConfig")},
                              ensure_ascii=False).encode("utf-8")) + 1000
    assert limits_live.fallback_bound(limits, post, rows) == expected
