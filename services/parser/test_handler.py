"""EB-T07: the Bank parser Lambda. One test group per acceptance criterion it covers in code
(criteria 1, 3, and 6 are in the image and in infra/modules/resumes, tested by `terraform test`)."""
import json
from datetime import datetime, timezone

import boto3
import pytest
from froop_logging import Logger
from moto import mock_aws

import handler
from classify import Outcome
from experience_bank import ExperienceBank, sample_files
from experience_bank.testing import seed_upload
from froop_keys.testing import create_table
from handler import lambda_handler, parse_key, process_upload

ALEX = "aaaaaaaa-0000-0000-0000-000000000001"
BUCKET = "froop-test-uploads"
NOW = 1_800_000_000


@pytest.fixture
def env():
    with mock_aws():
        dynamo = boto3.resource("dynamodb", region_name="us-east-1")
        table = dynamo.Table(create_table(dynamo.meta.client))
        s3 = boto3.client("s3", region_name="us-east-1")
        s3.create_bucket(Bucket=BUCKET)
        bank = ExperienceBank(table, s3, BUCKET, clock=lambda: NOW)
        logs, metrics, classified = [], [], []

        def classify(resume, sub):
            classified.append(sub)
            return Outcome(resume, "classification_deferred" if resume.leftovers else None)

        def upload(name, doc="doc1", status="awaiting_file"):
            seed_upload(table, ALEX, doc, status, uploaded_at=f"2027-01-15T08:00:0{len(classified)}.000000Z",
                        upload_expires_at=NOW + 900, pending_since=NOW)
            key = f"uploads/{ALEX}/{doc}.tex"
            s3.put_object(Bucket=BUCKET, Key=key, Body=sample_files.read(name))
            return key

        def run(key, classify_fn=classify, owner="req-1"):
            return process_upload(BUCKET, key, bank=bank, s3=s3, classify=classify_fn, owner=owner,
                                  log=Logger("parser", out=logs.append), count=metrics.append)
        yield {"bank": bank, "table": table, "s3": s3, "upload": upload, "run": run, "logs": logs,
               "metrics": metrics, "classified": classified}


# Criterion 2: the key gives sub and docId; anything else is rejected ------------------------------------------

def test_2_the_key_gives_sub_and_doc_id():
    assert parse_key(f"uploads/{ALEX}/doc-1.2.tex") == (ALEX, "doc-1.2")
    assert parse_key(f"uploads/{ALEX}/doc%3A1.tex") == (ALEX, "doc:1")  # S3 events URL-encode keys


@pytest.mark.parametrize("key", [
    f"resume/{ALEX}/doc1.tex", f"uploads/{ALEX}/doc1.pdf", f"uploads/{ALEX}/x/doc1.tex", f"uploads/{ALEX}/..tex",
    "uploads/doc1.tex", f"uploads/{ALEX}/.tex", f"uploads/not a sub/doc1.tex", "", None,
])
def test_2_keys_outside_the_layout_are_rejected(env, key):
    assert parse_key(key) is None
    assert env["run"](key) == "rejected_key" and env["classified"] == []


def test_2_a_parsed_upload_becomes_the_bank(env):
    key = env["upload"]("clean")
    assert env["run"](key) == "parsed"
    assert env["bank"].upload_status(ALEX, "doc1")["status"] == "parsed"
    assert env["bank"].get_bank(ALEX)["docId"] == "doc1"


@pytest.mark.parametrize("name,reason", [("dangerous_input", "dangerous_command"), ("invalid_utf8", "not_utf8"),
                                         ("over_1mb", "too_large")])
def test_2_a_rejected_upload_is_failed_with_its_reason(env, name, reason):
    key = env["upload"](name)
    assert env["run"](key) == "failed"
    assert env["bank"].upload_status(ALEX, "doc1") == {"status": "failed", "docId": "doc1", "reason": reason,
                                                      "isCurrentBank": False}


def test_2_leftovers_are_classified_and_the_status_says_why(env):
    key = env["upload"]("unrecognized_heading")
    assert env["run"](key) == "parsed_with_unclassified" and env["classified"] == [ALEX]
    status = env["bank"].upload_status(ALEX, "doc1")
    assert (status["status"], status["reason"]) == ("parsed_with_unclassified", "classification_deferred")


# Criterion 4: JSON logs with sub and docId, no resume text; metrics by outcome --------------------------------------

def test_4_logs_and_metrics(env):
    env["run"](env["upload"]("clean"))
    env["run"](env["upload"]("dangerous_input", doc="doc2"))
    env["run"](env["upload"]("unrecognized_heading", doc="doc3"))
    entries = [json.loads(line) for line in env["logs"]]
    assert [(e["sub"], e["docId"], e["outcome"]) for e in entries] == [
        (ALEX, "doc1", "parsed"), (ALEX, "doc2", "failed"), (ALEX, "doc3", "parsed_with_unclassified")]
    assert env["metrics"] == ["UploadsParsed", "UploadsFailed", "UploadsUnclassified"]
    text = " ".join(env["logs"])
    for item in env["bank"].get_items(ALEX, [f"doc1.{n:04d}" for n in range(1, 40)])["items"]:
        if len(item.get("text", "")) > 8:
            assert item["text"] not in text


# Criterion 5: a retried event changes nothing once the upload is processed --------------------------------------------

@pytest.mark.parametrize("name", ["clean", "dangerous_input"])
def test_5_a_retried_event_after_processing_changes_nothing(env, name):
    key = env["upload"](name)
    first = env["run"](key)
    before = env["table"].scan()["Items"]
    assert env["run"](key) == "not_claimed"
    assert env["run"](key, owner="req-2") == "not_claimed"
    assert env["table"].scan()["Items"] == before and first in ("parsed", "failed")


def test_5_an_expired_upload_is_not_parsed(env):
    key = env["upload"]("clean")
    env["bank"].clock = lambda: NOW + 10_000  # the link expired before the file arrived
    assert env["run"](key) == "not_claimed" and env["classified"] == []


def test_5_a_lambda_retry_after_a_crash_finishes_the_upload(env):
    key = env["upload"]("clean")

    def crash(resume, sub):
        raise RuntimeError("Lambda ran out of time")

    with pytest.raises(RuntimeError):
        env["run"](key, classify_fn=crash)
    assert env["bank"].upload_status(ALEX, "doc1")["status"] == "pending"
    assert env["run"](key, owner="req-2") == "parsed"  # the claim was released, so the retry (EB-025) completes it


def test_5_a_duplicate_event_while_another_run_holds_the_claim_does_nothing(env):
    key = env["upload"]("clean")
    claim = env["bank"].mark_file_arrived(ALEX, "doc1", owner="req-1")  # a run that's still going
    assert claim and env["run"](key, owner="req-2") == "not_claimed" and env["classified"] == []


def test_5_an_async_retry_with_the_same_request_id_takes_its_claim_back(env):
    key = env["upload"]("clean")
    env["bank"].mark_file_arrived(ALEX, "doc1", owner="req-1")  # killed by the timeout: no release
    assert env["run"](key, owner="req-1") == "parsed"


def crash_before_the_pointer_switch(bank, monkeypatch):
    """The run dies after the upload is `parsed` but before the bank becomes current."""
    real = bank._switch_pointer

    def crash_once(*args, **kwargs):
        monkeypatch.setattr(bank, "_switch_pointer", real)
        raise RuntimeError("Lambda timed out before the pointer switch")

    monkeypatch.setattr(bank, "_switch_pointer", crash_once)


def test_5_a_retry_after_a_crash_mid_publish_publishes_the_bank(env, monkeypatch):
    """Luke Campbell's second PR #20 review: the retried S3 event finishes the publication."""
    key = env["upload"]("clean")
    crash_before_the_pointer_switch(env["bank"], monkeypatch)
    with pytest.raises(RuntimeError):
        env["run"](key, owner="req-1")
    assert env["bank"].upload_status(ALEX, "doc1")["status"] == "parsed"
    assert env["bank"].current_doc_id(ALEX) is None  # parsed, but never published
    assert env["run"](key, owner="req-1") == "not_claimed"  # Lambda's one retry (EB-025)
    assert env["bank"].current_doc_id(ALEX) == "doc1" and env["bank"].get_bank(ALEX)["docId"] == "doc1"
    assert len(env["classified"]) == 1  # the retry published without parsing again


def test_5_an_older_uploads_retry_never_replaces_a_newer_bank(env, monkeypatch):
    old_key = env["upload"]("clean", doc="doc1")
    crash_before_the_pointer_switch(env["bank"], monkeypatch)
    with pytest.raises(RuntimeError):
        env["run"](old_key, owner="req-1")
    new_key = env["upload"]("clean", doc="doc2")  # issued later
    assert env["run"](new_key, owner="req-2") == "parsed"
    assert env["run"](old_key, owner="req-1") == "not_claimed"
    assert env["bank"].current_doc_id(ALEX) == "doc2"


def test_5_a_retry_after_a_finished_publication_changes_nothing(env):
    key = env["upload"]("clean")
    assert env["run"](key, owner="req-1") == "parsed"
    before = env["table"].scan()["Items"]
    assert env["run"](key, owner="req-1") == "not_claimed"
    assert env["table"].scan()["Items"] == before


# The Lambda entry point, and no Bedrock call without the reservation package -------------------------------------------

def test_lambda_handler_reads_s3_records(env, monkeypatch):
    key = env["upload"]("clean")
    monkeypatch.setattr(handler, "_from_env", lambda **_: {"bank": env["bank"], "s3": env["s3"],
                                                       "classify": lambda r, s: Outcome(r)})
    event = {"Records": [{"eventSource": "aws:s3", "s3": {"bucket": {"name": BUCKET}, "object": {"key": key}}}]}
    context = type("Context", (), {"aws_request_id": "req-9"})()
    assert lambda_handler(event, context) == ["parsed"]
    assert env["bank"].upload_status(ALEX, "doc1")["status"] == "parsed"


@pytest.fixture
def caps(monkeypatch):
    for name in ("COST_CAP_USER_PER_HOUR", "COST_CAP_PLATFORM_PER_HOUR", "COST_CAP_PLATFORM_PER_DAY"):
        monkeypatch.setenv(name, "10000")


def test_missing_price_preserves_upload(env, caps, monkeypatch):
    monkeypatch.setenv("TABLE_NAME", env["table"].name)
    monkeypatch.setenv("UPLOADS_BUCKET", BUCKET)
    monkeypatch.setenv("BEDROCK_MODEL_PARSER_LEFTOVERS", "m")
    monkeypatch.delenv("BEDROCK_PRICING", raising=False)
    classify = handler._from_env()["classify"]

    key = env["upload"]("unrecognized_heading")
    assert env["run"](key, classify_fn=classify) == "parsed_with_unclassified"
    assert env["bank"].upload_status(ALEX, "doc1")["reason"] == "blocked_configuration"


def test_the_bedrock_client_never_retries_on_its_own(monkeypatch, caps):
    for name, value in {"BEDROCK_MODEL_PARSER_LEFTOVERS": "m", "TABLE_NAME": "t", "UPLOADS_BUCKET": "b",
                        "AWS_DEFAULT_REGION": "us-east-1"}.items():
        monkeypatch.setenv(name, value)
    made = {}
    real_client = boto3.client

    def client(service, **kwargs):
        made[service] = kwargs.get("config")
        return real_client(service, **kwargs)

    monkeypatch.setattr(handler.boto3, "client", client)
    handler._from_env()
    config = made["bedrock-runtime"]
    assert config.retries["total_max_attempts"] == 1 and config.read_timeout == 20

def test_configured_lambda_budget_persists_reservation(env, caps, monkeypatch):
    monkeypatch.setenv("TABLE_NAME", env["table"].name)
    monkeypatch.setenv("BEDROCK_PRICING", json.dumps({"version": "fixture", "regions": {
        "us-east-1": {"m": {"input_per_1000": 2, "output_per_1000": 5}}}}))
    monkeypatch.setenv("BEDROCK_PRICING_VERSION", "fixture")
    monkeypatch.setenv("BEDROCK_MODEL_PARSER_LEFTOVERS", "m")
    monkeypatch.setenv("UPLOADS_BUCKET", BUCKET)
    # Capture the configured budget that the Lambda passes into the classifier.
    monkeypatch.setattr(handler, "classify_leftovers", lambda resume, **deps: deps["budget"])
    budget = handler._from_env()["classify"](None, ALEX)
    now = datetime.now(timezone.utc)
    amount = budget.estimate_micro_usd("m", 1000, 1000)
    assert amount == 7
    assert budget.reserve(ALEX, "test", amount, now)["status"] == "reserved"
    assert budget.reserve(ALEX, "test", amount, now)["status"] == "already_reserved"


# OPS-T08 (OPS-Q15): logs and metrics go through libs/froop_logging ------------------------------------------

def test_logs_and_outcome_metrics_go_through_the_shared_helper(env, capsys):
    capsys.readouterr()
    process_upload(BUCKET, env["upload"]("clean"), bank=env["bank"], s3=env["s3"], classify=lambda r, s: Outcome(r),
                   owner="req-1", log=Logger("parser", out=env["logs"].append))
    entry = json.loads(env["logs"][-1])
    assert (entry["service"], entry["level"], entry["message"], entry["sub"], entry["docId"]) == (
        "parser", "INFO", "parsed", ALEX, "doc1")
    [metric] = [json.loads(line) for line in capsys.readouterr().out.splitlines() if "_aws" in line]
    assert metric["UploadsParsed"] == 1
    assert metric["_aws"]["CloudWatchMetrics"][0]["Namespace"] == "Froop/Parser"
