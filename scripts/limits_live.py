"""OPS-T16 criterion 4 (SYS-TC-12): the live limits check, for OPS-T14's smoke run to call.

It reads the Matcher's deployed limits from the Lambda's own configuration (nothing hard-coded),
builds the request the Matcher would send for every stored Jobicy posting with a realistic bank,
and reports how many would be rejected as `ranking_input_too_large` under the byte fallback the
Matcher uses when CountTokens is refused (Nova Micro on dev). It also counts the size rejections
the Matcher has actually recorded on Work items, by reason. Output is counts only: no posting
text, titles, keys, or student IDs.

    report = size_report(lambda_client, dynamodb_client, "froop-dev", bank)
    problems = check(report, threshold=0.05)   # [] when typical postings pass

Command line (read-only; credentials from the environment, region us-east-1):
    python scripts/limits_live.py [--threshold 0.05] [--bank libs/.../bank_2page.json]
"""
import argparse
import importlib.util
import json
import os
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_BANK = ROOT / "libs/experience_bank/contracts/limits/bank_2page.json"
SIZE_REASONS = frozenset({"ranking_input_too_large", "ranking_result_too_large"})
DEFAULT_OVERHEAD = 1000  # rank_work.Limits' default; the Matcher's Terraform doesn't set the variable


def _bank_ranking():
    spec = importlib.util.spec_from_file_location("bank_ranking", ROOT / "services/matcher/bank_ranking.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def deployed_limits(lambda_client, function="froop-dev-matcher"):
    env = lambda_client.get_function_configuration(FunctionName=function)["Environment"]["Variables"]
    return {"model": env.get("BEDROCK_MODEL_MATCHER_RANK", "unset"), "input": int(env["MATCHER_MAX_INPUT_TOKENS"]),
            "output": int(env["MATCHER_MAX_OUTPUT_TOKENS"]),
            "overhead": int(env.get("MATCHER_REQUEST_OVERHEAD_TOKENS", DEFAULT_OVERHEAD)),
            "ranker": env.get("MATCHER_RANKER", "bedrock")}


def _scan(dynamodb_client, table, **kwargs):
    pager = dynamodb_client.get_paginator("scan")
    for page in pager.paginate(TableName=table, **kwargs):
        yield from page["Items"]


def fallback_bound(limits, post, rows, ranking=None):
    """The Matcher's byte-fallback input bound for one posting (rank_work._rank_with_bedrock)."""
    ranking = ranking or _bank_ranking()
    args = ranking.request(limits["model"], limits["output"], post, rows)
    model_input = {k: args[k] for k in ("system", "messages", "toolConfig")}
    return len(json.dumps(model_input, ensure_ascii=False).encode("utf-8")) + limits["overhead"]


def size_report(lambda_client, dynamodb_client, table, bank, *, function="froop-dev-matcher"):
    limits = deployed_limits(lambda_client, function)
    ranking = _bank_ranking()
    rows = ranking.candidates(bank)
    total = over = 0
    for item in _scan(dynamodb_client, table, FilterExpression="itemType = :p",
                      ExpressionAttributeValues={":p": {"S": "Posting"}},
                      ProjectionExpression="title, description"):
        post = {k: item.get(k, {}).get("S", "") for k in ("title", "description")}
        total += 1
        over += fallback_bound(limits, post, rows, ranking) > limits["input"]
    recorded = Counter()
    for item in _scan(dynamodb_client, table, FilterExpression="itemType = :w AND attribute_exists(errorCode)",
                      ExpressionAttributeValues={":w": {"S": "Work"}}, ProjectionExpression="errorCode"):
        recorded[item["errorCode"]["S"]] += 1
    return {"limits": {k: limits[k] for k in ("input", "output", "overhead", "ranker")},
            "postings": total, "overLimit": over, "rate": (over / total) if total else 0.0,
            "recordedByReason": dict(recorded),
            "recordedSizeRejections": sum(n for reason, n in recorded.items() if reason in SIZE_REASONS)}


def check(report, threshold):
    """The SYS-TC-12 gate: fail when more than `threshold` of stored postings would be too large."""
    if report["postings"] == 0:
        return ["no stored postings to check"]
    if report["rate"] > threshold:
        return [f"{report['overLimit']} of {report['postings']} postings ({report['rate']:.1%}) exceed the "
                f"input bound {report['limits']['input']}, above the {threshold:.1%} threshold"]
    return []


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--threshold", type=float, default=float(os.environ.get("SMOKE_SIZE_REJECTION_THRESHOLD", "0.05")))
    parser.add_argument("--bank", type=Path, default=DEFAULT_BANK)
    parser.add_argument("--table", default="froop-dev")
    args = parser.parse_args(argv)
    import boto3  # only for the command line; tests pass fake or moto clients
    report = size_report(boto3.client("lambda", region_name="us-east-1"),
                         boto3.client("dynamodb", region_name="us-east-1"), args.table,
                         json.loads(args.bank.read_text(encoding="utf-8")))
    print(json.dumps(report, sort_keys=True))
    problems = check(report, args.threshold)
    for line in problems:
        print("FAIL " + line)
    print("PASS sys-tc-12 size check" if not problems else "FAIL sys-tc-12 size check")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
