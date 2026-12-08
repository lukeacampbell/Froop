"""OPS-T17 criterion 1 (EB-TC-14): the parser's logs carry no resume text, email address or token.

A canary resume goes through the success path, an unclassified-leftovers path, a rejected upload,
and a classifier that crashes with the canary in its error. Every line written anywhere is checked.
"""
import logging

import boto3
import pytest
from froop_logging import Logger
from froop_logging.testing import EMAIL, RESUME_PHRASE, TOKEN, captured, leaks
from moto import mock_aws

from classify import Outcome
from experience_bank import ExperienceBank, sample_files
from experience_bank.testing import seed_upload
from froop_keys.testing import create_table
from handler import lambda_handler, process_upload

ALEX = "aaaaaaaa-0000-0000-0000-000000000001"
BUCKET = "froop-test-uploads"
NOW = 1_800_000_000


def canary_resume(name="clean"):
    text = sample_files.read(name).decode("utf-8")
    text = text.replace("Cut report generation time by 40\\% by caching \\textbf{SQL} queries",
                        f"{RESUME_PHRASE} {TOKEN}")
    return text.replace("alex@example.com", EMAIL).encode("utf-8")


@pytest.fixture
def env():
    with mock_aws():
        dynamo = boto3.resource("dynamodb", region_name="us-east-1")
        table = dynamo.Table(create_table(dynamo.meta.client))
        s3 = boto3.client("s3", region_name="us-east-1")
        s3.create_bucket(Bucket=BUCKET)
        bank = ExperienceBank(table, s3, BUCKET, clock=lambda: NOW)
        logs = []

        def upload(body, doc):
            seed_upload(table, ALEX, doc, "awaiting_file", uploaded_at="2027-01-15T08:00:00.000000Z",
                        upload_expires_at=NOW + 900, pending_since=NOW)
            key = f"uploads/{ALEX}/{doc}.tex"
            s3.put_object(Bucket=BUCKET, Key=key, Body=body)
            return key

        def run(key, classify):
            return process_upload(BUCKET, key, bank=bank, s3=s3, classify=classify, owner="req-1",
                                  log=Logger("parser", out=logs.append))
        yield upload, run, logs


def test_ops_t17_criterion_1_parser_success_and_failure_paths_log_no_canary(env, capsys, caplog):
    caplog.set_level(logging.INFO)  # botocore DEBUG would echo the test's own S3 upload body; Lambda never logs at DEBUG
    upload, run, logs = env
    assert run(upload(canary_resume(), "doc1"), lambda r, s: Outcome(r)) == "parsed"
    leftovers = canary_resume("unrecognized_heading").replace(
        b"\\section{", f"\\section{{{RESUME_PHRASE} ".encode(), 1)
    assert run(upload(leftovers, "doc2"), lambda r, s: Outcome(r, "classification_deferred")) in (
        "parsed_with_unclassified", "parsed")
    dangerous = sample_files.read("dangerous_input") + f"\n% {RESUME_PHRASE} {EMAIL}\n".encode()
    assert run(upload(dangerous, "doc3"), lambda r, s: Outcome(r)) == "failed"

    def crash(resume, sub):
        raise RuntimeError(f"model echoed {RESUME_PHRASE} to {EMAIL} with {TOKEN}")
    with pytest.raises(RuntimeError):
        run(upload(canary_resume(), "doc4"), crash)
    assert len(logs) >= 3
    assert leaks(captured(logs, capsys, caplog)) == []


def test_ops_t17_criterion_1_parser_lambda_entry_point_logs_no_canary(env, capsys, caplog, monkeypatch):
    # The real entry point with its default logger (stdout) and a malformed record holding canaries.
    caplog.set_level(logging.INFO)  # botocore DEBUG would echo the test's own S3 upload body; Lambda never logs at DEBUG
    monkeypatch.setenv("UPLOADS_BUCKET", BUCKET)
    event = {"Records": [{"s3": {"bucket": {"name": BUCKET},
                                 "object": {"key": f"uploads/{EMAIL}/{RESUME_PHRASE}.tex"}}}]}
    try:
        lambda_handler(event, None)
    except Exception:  # the outcome doesn't matter here, only what was written
        pass
    assert leaks(captured((), capsys, caplog)) == []
