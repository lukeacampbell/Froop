"""OPS-T16: realistic-size postings and banks through the Matcher's input bound (JDM-TC-17).

Limits are read from where the deployed Matcher gets them, not written here:
- `MATCHER_MAX_INPUT_TOKENS` and `MATCHER_MAX_OUTPUT_TOKENS` from the `matcher_max_input_tokens`
  and `matcher_max_output_tokens` defaults in `infra/envs/dev/variables.tf` (passed through
  `infra/modules/ingestion/matcher.tf`); `TF_VARS_JSON` doesn't override them on dev (2026-12-08);
- the request overhead: Terraform sets no variable and `handler.py` builds `Limits` without one,
  so the Lambda uses `Limits`' default.

The banks are the parser's output for the synthetic one-, two- and three-page resumes
(`libs/experience_bank/contracts/limits/`, kept in step by services/parser/test_limits_realistic.py).
Postings are sized from dev's stored Jobicy descriptions (scripts/make_limits_fixtures.py).

"CountTokens working" uses a fake that counts one token per four UTF-8 bytes, roughly what a real
tokenizer gives for English HTML. "Denied" is the byte fallback the Matcher uses on dev, where Nova
Micro rejects CountTokens: the whole request's UTF-8 bytes plus the overhead.
"""
import json
import math
import re
from dataclasses import fields
from pathlib import Path
from unittest.mock import Mock

import pytest
from botocore.exceptions import ClientError

from bank_ranking import candidates
from rank_work import Limits, MatcherRanker

ROOT = Path(__file__).resolve().parents[2]
POSTINGS = Path(__file__).parent / "fixtures/limits"
BANKS = ROOT / "libs/experience_bank/contracts/limits"
KINDS = ("short", "typical", "long")
PAGES = ("1page", "2page", "3page")


def terraform_default(name):
    text = (ROOT / "infra/envs/dev/variables.tf").read_text(encoding="utf-8")
    return int(re.search(rf'variable "{name}" \{{[^}}]*?default\s*=\s*(\d+)', text, re.S).group(1))


OVERHEAD = next(f.default for f in fields(Limits) if f.name == "request_overhead_tokens")
LIMITS = Limits("fixture", terraform_default("matcher_max_input_tokens"),
                terraform_default("matcher_max_output_tokens"), OVERHEAD)


def load_posting(kind):
    return json.loads((POSTINGS / f"posting_{kind}.json").read_text(encoding="utf-8"))


def load_rows(pages):
    return candidates(json.loads((BANKS / f"bank_{pages}.json").read_text(encoding="utf-8")))


def ranker(count_tokens):
    bedrock = Mock()
    if count_tokens == "working":
        bedrock.count_tokens.side_effect = lambda **kw: {
            "inputTokens": math.ceil(len(json.dumps(kw["input"]["converse"], ensure_ascii=False).encode("utf-8")) / 4)}
    else:
        bedrock.count_tokens.side_effect = ClientError({"Error": {"Code": "ValidationException"}}, "CountTokens")
    budget = Mock()
    budget.estimate_micro_usd.return_value = 1
    r = MatcherRanker(None, "table", None, budget, bedrock, LIMITS)
    r._park = Mock(return_value=None)
    r._invoke = Mock(return_value={"ranked": True})
    return r


def rank(count_tokens, post, rows):
    r = ranker(count_tokens)
    result = r._rank_with_bedrock(Mock(), post, rows, check=lambda: True)
    return r, result


@pytest.mark.parametrize("kind", KINDS)
def test_ops_t16_criterion_1_posting_fixtures_are_synthetic_and_small(kind):
    path = POSTINGS / f"posting_{kind}.json"
    post = load_posting(kind)
    assert path.stat().st_size < 1_000_000 and set(post) == {"title", "description"}
    assert not re.search(r"[\w.+-]+@[\w-]+\.", post["description"])  # no contact details


def test_ops_t16_criterion_1_sizes_span_real_jobicy_descriptions():
    # dev, 2026-12-08: min 1037, median 5547, max 20252 bytes (scripts/make_limits_fixtures.py)
    short, typical, long = (len(load_posting(k)["description"].encode("utf-8")) for k in KINDS)
    assert 1037 <= short < 3086 and 3086 <= typical <= 8542 and 15492 <= long <= 20252


def test_ops_t16_criterion_2_limits_come_from_the_lambda_configuration():
    module = (ROOT / "infra/modules/ingestion/matcher.tf").read_text(encoding="utf-8")
    assert "MATCHER_MAX_INPUT_TOKENS        = tostring(var.matcher_max_input_tokens)" in module
    assert "MATCHER_REQUEST_OVERHEAD_TOKENS" not in module  # so the Lambda uses Limits' default
    handler = (Path(__file__).parent / "handler.py").read_text(encoding="utf-8")
    assert "Limits(config.model_id, config.max_input_tokens, config.max_output_tokens)" in handler
    assert LIMITS.input_tokens > LIMITS.request_overhead_tokens and LIMITS.output_tokens > 0


@pytest.mark.parametrize("count_tokens", ["working", "denied"])
@pytest.mark.parametrize("pages", PAGES)
@pytest.mark.parametrize("kind", KINDS)
def test_ops_t16_criterion_2_and_3_realistic_postings_are_ranked_whole(kind, pages, count_tokens):
    post, rows = load_posting(kind), load_rows(pages)
    r, result = rank(count_tokens, post, rows)
    assert result == {"ranked": True}, f"{kind} posting with a {pages} bank was parked: {r._park.call_args}"
    r._park.assert_not_called()
    args = r._invoke.call_args.args[1]
    sent = json.loads(args["messages"][0]["content"][0]["text"])
    assert sent["job"] == post  # nothing truncated
    assert [row["id"] for row in sent["candidates"]] == list(rows)
    assert args["inferenceConfig"]["maxTokens"] == LIMITS.output_tokens


@pytest.mark.parametrize("count_tokens", ["working", "denied"])
def test_ops_t16_criterion_3_an_oversize_posting_is_rejected_for_the_documented_reason(count_tokens):
    post = load_posting("long")
    filler = "<p>Synthetic filler paragraph for an oversize posting.</p>"
    # Past the bound in both modes: the fake tokenizer counts a quarter of the bytes.
    post = dict(post, description=filler * (4 * LIMITS.input_tokens // len(filler) + 1))
    r, result = rank(count_tokens, post, load_rows("3page"))
    assert result is None
    r._park.assert_called_once()
    assert r._park.call_args.args[1:] == ("failed", "ranking_input_too_large")
    r._invoke.assert_not_called()
    r.budget.reserve.assert_not_called()


def test_ops_t16_headroom_report(capsys):
    """Not a gate: prints how much of the input bound the largest realistic request uses."""
    worst = 0
    for kind in KINDS:
        for pages in PAGES:
            r = ranker("denied")
            r._rank_with_bedrock(Mock(), load_posting(kind), load_rows(pages), check=lambda: True)
            args = r._invoke.call_args.args[1]
            model_input = {k: args[k] for k in ("system", "messages", "toolConfig")}
            worst = max(worst, len(json.dumps(model_input, ensure_ascii=False).encode("utf-8")) + OVERHEAD)
    print(f"largest realistic byte-fallback bound {worst} of {LIMITS.input_tokens}")
    assert worst <= LIMITS.input_tokens
