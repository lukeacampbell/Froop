"""OPS-T17 criterion 1: the scraper logs no job description, title, address or token.

The real Lambda entry point runs on moto with a fake Jobicy feed whose postings hold the
canaries, then once more with a feed that fails and echoes them back in its error. Plain
unittest, like the rest of this folder (discovery.yml runs it without pytest).
"""
import contextlib
import io
import json
import logging
import os
import unittest
from unittest.mock import Mock, patch

import boto3
from froop_logging.testing import EMAIL, POSTING_PHRASE, TOKEN, leaks
from moto import mock_aws

import handler
from froop_keys import SOURCE_ID
from froop_keys.testing import create_table
from jobicy import FeedError
from test_jobicy import FakeClient

CANARY = f"{POSTING_PHRASE} {EMAIL} {TOKEN}"
AWS_ENV = {"AWS_ACCESS_KEY_ID": "testing", "AWS_SECRET_ACCESS_KEY": "testing", "AWS_DEFAULT_REGION": "us-east-1"}


def canary_page():
    return json.dumps(dict(jobCount=2, nextCursor=None, hasMore=False, jobs=[
        dict(id=i, jobTitle=f"{POSTING_PHRASE} Intern", companyName=f"{POSTING_PHRASE} Inc", jobGeo="USA",
             url=f"https://jobicy.com/jobs/{i}-intern", pubDate="2026-11-27 12:00:00",
             jobDescription=f"<p>{CANARY}</p><p>Write to {EMAIL}</p>") for i in (7, 8)])).encode()


class LogPrivacyTests(unittest.TestCase):
    def setUp(self):
        env = patch.dict(os.environ, AWS_ENV)
        env.start()
        self.addCleanup(env.stop)
        for name in ("AWS_PROFILE", "AWS_DEFAULT_PROFILE", "AWS_SESSION_TOKEN"):
            os.environ.pop(name, None)
        self.mock = mock_aws()
        self.mock.start()
        self.addCleanup(self.mock.stop)
        self.db = boto3.client("dynamodb", region_name="us-east-1")
        os.environ["SCRAPE_QUEUE_URL"] = boto3.client("sqs", region_name="us-east-1").create_queue(
            QueueName="scrape")["QueueUrl"]

    def run_handler(self, feed, table, lines):
        os.environ["TABLE_NAME"] = table
        context = Mock(function_name="froop-test", aws_request_id="req-1")
        context.get_remaining_time_in_millis.return_value = 120000
        record = {"messageId": "m1", "body": json.dumps({"schemaVersion": 1, "sourceId": SOURCE_ID})}
        with patch.object(handler, "JobicyClient", lambda: feed):
            return handler.lambda_handler({"Records": [record]}, context, out=lines.append)

    def test_ops_t17_criterion_1_scraper_success_and_failure_log_no_canary(self):
        lines, stdout, stderr, logged = [], io.StringIO(), io.StringIO(), io.StringIO()
        capture = logging.StreamHandler(logged)
        root = logging.getLogger()
        root.addHandler(capture)
        level = root.level
        root.setLevel(logging.INFO)  # botocore DEBUG would echo request bodies; Lambda never logs DEBUG
        try:
            with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
                ok = self.run_handler(FakeClient(canary_page()), create_table(self.db), lines)
                # A fresh table, so discovery is due again and the failing feed is actually read.
                failed = self.run_handler(FakeClient(FeedError(f"bad response: {CANARY}")),
                                          create_table(self.db, "froop-test-2"), lines)
        finally:
            root.removeHandler(capture)
            root.setLevel(level)
        self.assertEqual(ok, {"batchItemFailures": []})
        self.assertEqual(failed, {"batchItemFailures": [{"itemIdentifier": "m1"}]})
        out = lines + [stdout.getvalue(), stderr.getvalue(), logged.getvalue()]
        self.assertTrue(any("posting_discovered" in line for line in out))
        self.assertTrue(any("jobicy_discovery_failed" in line for line in out))
        self.assertEqual(leaks(out), [])
