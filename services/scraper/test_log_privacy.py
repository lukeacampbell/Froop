"""OPS-T17 criterion 1: the scraper logs no job description, title, address or token.

The real Lambda entry point runs on moto with a fake Jobicy feed whose postings hold the
canaries, then once more with a feed that fails and echoes them back in its error.
"""
import json
import logging
from unittest.mock import Mock

import boto3
import pytest
from froop_logging.testing import EMAIL, POSTING_PHRASE, TOKEN, captured, leaks
from moto import mock_aws

import handler
from froop_keys import SOURCE_ID
from froop_keys.testing import create_table
from jobicy import FeedError
from test_jobicy import FakeClient

CANARY = f"{POSTING_PHRASE} {EMAIL} {TOKEN}"


def canary_page():
    return json.dumps(dict(jobCount=2, nextCursor=None, hasMore=False, jobs=[
        dict(id=i, jobTitle=f"{POSTING_PHRASE} Intern", companyName=f"{POSTING_PHRASE} Inc", jobGeo="USA",
             url=f"https://jobicy.com/jobs/{i}-intern", pubDate="2026-11-27 12:00:00",
             jobDescription=f"<p>{CANARY}</p><p>Write to {EMAIL}</p>") for i in (7, 8)])).encode()


@pytest.fixture
def lambda_env(monkeypatch):
    for name in ("AWS_PROFILE", "AWS_DEFAULT_PROFILE", "AWS_SESSION_TOKEN"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "testing")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "testing")
    monkeypatch.setenv("AWS_DEFAULT_REGION", "us-east-1")
    with mock_aws():
        db = boto3.client("dynamodb", region_name="us-east-1")
        queue = boto3.client("sqs", region_name="us-east-1").create_queue(QueueName="scrape")["QueueUrl"]
        monkeypatch.setenv("TABLE_NAME", create_table(db))
        monkeypatch.setenv("SCRAPE_QUEUE_URL", queue)
        yield db


def run(feed, monkeypatch, lines):
    monkeypatch.setattr(handler, "JobicyClient", lambda: feed)
    context = Mock(function_name="froop-test", aws_request_id="req-1")
    context.get_remaining_time_in_millis.return_value = 120000
    record = {"messageId": "m1", "body": json.dumps({"schemaVersion": 1, "sourceId": SOURCE_ID})}
    return handler.lambda_handler({"Records": [record]}, context, out=lines.append)


def test_ops_t17_criterion_1_scraper_success_and_failure_log_no_canary(lambda_env, monkeypatch, capsys, caplog):
    caplog.set_level(logging.INFO)  # botocore DEBUG would echo request bodies; Lambda never logs DEBUG
    lines = []
    assert run(FakeClient(canary_page()), monkeypatch, lines) == {"batchItemFailures": []}
    monkeypatch.setenv("TABLE_NAME", create_table(lambda_env, "froop-test-2"))  # a fresh table: discovery is due again
    failed = run(FakeClient(FeedError(f"bad response: {CANARY}")), monkeypatch, lines)
    assert failed == {"batchItemFailures": [{"itemIdentifier": "m1"}]}
    out = captured(lines, capsys, caplog)
    assert any("posting_discovered" in line for line in out) and any("jobicy_discovery_failed" in line for line in out)
    assert leaks(out) == []
