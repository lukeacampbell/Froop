"""OPS-T16: realistic-size resumes through the parser, under the limits Terraform gives it (EB-TC-12).

Limits come from the `parser` variable's default in `infra/envs/dev/variables.tf`, the object
`infra/modules/resumes/parser.tf` turns into the Lambda's PARSER_* environment variables. No limit
is written in this file. (`TF_VARS_JSON` can override the object on dev; it isn't in the repository.
On 2026-12-08 it only sets `max_leftover_sections` to 0, which sends nothing to Bedrock at all.)

The parser has no CountTokens path: it always reserves the byte bound of the whole Converse request
plus `request_overhead_tokens` (EB-024 amendment A), so "CountTokens denied" is its only mode.

Regenerate the bank fixtures after changing a resume:
    FROOP_WRITE_FIXTURES=1 python scripts/run_tests.py services/parser
"""
import json
import os
import re
from dataclasses import replace
from pathlib import Path

import boto3
import pytest
from moto import mock_aws

from bank_items import to_bank_items
from classify import Settings, _converse_args, _request, classify_leftovers, input_token_bound
from experience_bank import ExperienceBank
from experience_bank.testing import seed_upload
from froop_keys.testing import create_table
from froop_logging import Logger
from reader import read_upload
from structure import parse_resume
from test_classify import ALEX, MODEL, Bedrock, Budget

ROOT = Path(__file__).resolve().parents[2]
LIMITS = ROOT / "libs/experience_bank/contracts/limits"
RESUMES = [f"resume_{pages}page" for pages in (1, 2, 3)]


def terraform_parser_settings():
    """The `parser` object's default, as the Lambda gets it through PARSER_* variables."""
    text = (ROOT / "infra/envs/dev/variables.tf").read_text(encoding="utf-8")
    block = re.search(r'variable "parser" \{.*?default\s*=\s*\{(.*?)\}', text, re.S).group(1)
    values = {k: int(v) for k, v in re.findall(r"(\w+)\s*=\s*(\d+)", block)}
    return Settings(model_id=MODEL, max_sections=values["max_leftover_sections"],
                    max_section_chars=values["max_section_chars"], max_output_tokens=values["max_output_tokens"],
                    timeout_seconds=values["bedrock_timeout_seconds"],
                    request_overhead_tokens=values["request_overhead_tokens"])


SETTINGS = terraform_parser_settings()


def source(name):
    return (LIMITS / f"{name}.tex").read_bytes()


def parsed(name):
    return parse_resume(read_upload(source(name)))


def bank_for(name):
    with mock_aws():
        dynamo = boto3.resource("dynamodb", region_name="us-east-1")
        table = dynamo.Table(create_table(dynamo.meta.client))
        s3 = boto3.client("s3", region_name="us-east-1")
        s3.create_bucket(Bucket="froop-test-uploads")
        bank = ExperienceBank(table, s3, "froop-test-uploads", clock=lambda: 1_800_000_000)
        doc = f"limits-{name.replace('_', '-')}"
        seed_upload(table, ALEX, doc, "pending", uploaded_at="2027-01-15T08:00:00.000000Z",
                    upload_expires_at=1_800_000_900, pending_since=1_800_000_000)
        resume = parsed(name)
        bank.store_bank(ALEX, doc, to_bank_items(resume, doc),
                        status="parsed_with_unclassified" if resume.leftovers else "parsed",
                        header_missing=resume.header_missing)
        return bank.get_bank(ALEX)


@pytest.mark.parametrize("name", RESUMES)
def test_ops_t16_criterion_1_resume_fixtures_are_synthetic_and_small(name):
    text = source(name)
    assert len(text) < 1_000_000
    emails = set(re.findall(rb"[\w.+-]+@[\w.-]+", text))
    assert emails <= {b"sam@example.com"}  # only the reserved example domain, no real contact details


@pytest.mark.parametrize("name", RESUMES)
def test_ops_t16_criterion_1_bank_fixture_matches_the_parser(name):
    # The Matcher's limits test reads these banks instead of importing the parser (root AGENTS.md rules).
    path = LIMITS / f"bank_{name.removeprefix('resume_')}.json"
    current = bank_for(name)
    if os.environ.get("FROOP_WRITE_FIXTURES") == "1":
        path.write_text(json.dumps(current, indent=1, ensure_ascii=False) + "\n", encoding="utf-8", newline="\n")
    assert path.stat().st_size < 1_000_000
    assert json.loads(path.read_text(encoding="utf-8")) == current
    assert current["status"] == ("parsed" if name == "resume_1page" else "parsed_with_unclassified")


@pytest.mark.parametrize("name", RESUMES)
def test_ops_t16_criterion_2_every_leftover_fits_the_configured_limits(name):
    resume = parsed(name)
    assert resume.sections, "a realistic resume parses into sections"
    for left in resume.leftovers:
        assert len(left.source.source) <= SETTINGS.max_section_chars
        bound = input_token_bound(_converse_args(_request(left, "section-x", SETTINGS), SETTINGS), SETTINGS)
        assert SETTINGS.request_overhead_tokens < bound


def run(resume, settings):
    bedrock, budget, logs = Bedrock(), Budget(), []
    outcome = classify_leftovers(resume, sub=ALEX, bedrock=bedrock, budget=budget, settings=settings,
                                 token=lambda: "7f3a9c", attempt_id=lambda: "a1",
                                 log=Logger("parser", out=logs.append), emit_metrics=lambda _: None)
    return outcome, bedrock, [json.loads(line) for line in logs]


def test_ops_t16_criterion_3_a_typical_leftover_is_sent_whole():
    resume = parsed("resume_3page")
    left = resume.leftovers[0]
    settings = replace(SETTINGS, max_sections=max(1, SETTINGS.max_sections))
    _, bedrock, _ = run(resume, settings)
    assert len(bedrock.calls) == 1
    sent = bedrock.calls[0]["messages"][0]["content"][0]["text"]
    assert left.source.source in sent  # the section goes to the model whole, never cut down


def test_ops_t16_criterion_3_an_oversize_leftover_is_kept_whole_and_not_sent():
    text = source("resume_3page").decode("utf-8")
    start, end = text.index("\\section{Volunteer Work}"), text.index("\\end{document}")
    body = text[start:end].split("\n", 1)[1]
    copies = SETTINGS.max_section_chars // len(body) + 1  # just past the configured limit
    big = parse_resume(read_upload((text[:end].replace(body, body * copies) + text[end:]).encode("utf-8")))
    left, = big.leftovers
    assert len(left.source.source) > SETTINGS.max_section_chars
    outcome, bedrock, logs = run(big, replace(SETTINGS, max_sections=max(1, SETTINGS.max_sections)))
    assert bedrock.calls == []
    assert [e["why"] for e in logs if e["message"] == "leftover_not_sent"] == ["section_too_long"]
    assert outcome.resume.leftovers == [left] and outcome.unclassified_reason == "not_classified"
