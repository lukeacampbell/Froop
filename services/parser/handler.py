"""EB-T07: the Bank parser Lambda. One S3 object-created event on `uploads/` in, one bank out.

For each record:
1. The key must be `uploads/{sub}/{docId}.tex`; anything else is logged and dropped (criterion 2).
2. `mark_file_arrived` claims the upload, with the Lambda request ID as owner (EB-T05).
   An upload already parsed, failed, or expired, or one another run holds a live claim
   on, changes nothing (criterion 5). An async retry keeps its request ID, so it takes
   its own claim back at once; a run that fails releases its claim before re-raising.
3. Read (EB-T03), parse (EB-T04), classify leftovers under the budget (EB-T06), and
   store the bank (EB-T05). A rejected upload is marked `failed` with its reason.
Any other error is raised, so Lambda retries once and then sends the event to the
parser's DLQ (EB-021, EB-025). Logs carry sub and docId only, never resume text (OPS-I04).
"""
import json
import os
import re
import time
from urllib.parse import unquote_plus

import boto3
from botocore.config import Config

from bank_items import to_bank_items
from classify import Settings, classify_leftovers
from experience_bank import ExperienceBank
from froop_budget import Budget, Caps, ModelPrice, Pricing
from reader import MAX_UPLOAD_BYTES, Deadline, UploadRejected, read_upload
from structure import parse_resume

_KEY = re.compile(r"uploads/([A-Za-z0-9-]{1,128})/([A-Za-z0-9._:-]{1,200})\.tex")


def parse_key(key):
    """(sub, docId) from `uploads/{sub}/{docId}.tex`, or None if the key doesn't fit the layout."""
    match = _KEY.fullmatch(unquote_plus(key or ""))
    if not match or match.group(2) in (".", "..") or ".." in match.group(2):
        return None
    return match.group(1), match.group(2)


def _emf(name):
    print(json.dumps({"_aws": {"Timestamp": int(time.time() * 1000), "CloudWatchMetrics": [
        {"Namespace": "Froop/Parser", "Dimensions": [[]], "Metrics": [{"Name": name, "Unit": "Count"}]}]}, name: 1}))


def process_upload(bucket, key, *, bank, s3, classify, owner=None, deadline=Deadline.from_env, log=print,
                   count=_emf):
    """Parse one uploaded file into the student's bank. Returns the outcome."""
    parsed_key = parse_key(key)
    if parsed_key is None:
        log(json.dumps({"component": "parser", "outcome": "rejected_key"}))
        return "rejected_key"
    sub, doc_id = parsed_key

    def done(outcome, metric=None, **extra):
        log(json.dumps({"component": "parser", "outcome": outcome, "sub": sub, "docId": doc_id, **extra}))
        if metric:
            count(metric)
        return outcome

    claim = bank.mark_file_arrived(sub, doc_id, owner=owner)
    if not claim:
        return done("not_claimed")
    try:
        return _parse(bucket, key, sub, doc_id, claim, bank, s3, classify, deadline, done)
    except Exception:
        bank.release_claim(sub, doc_id, claim)  # so the retry can parse at once (EB-025)
        raise


def _parse(bucket, key, sub, doc_id, claim, bank, s3, classify, deadline, done):

    # Read one byte past the limit, so an oversized file is rejected without loading it all.
    body = s3.get_object(Bucket=bucket, Key=unquote_plus(key), Range=f"bytes=0-{MAX_UPLOAD_BYTES}")["Body"].read()
    try:
        limit = deadline()
        resume = parse_resume(read_upload(body, limit), limit)
    except UploadRejected as rejected:
        bank.mark_failed(sub, doc_id, rejected.reason)
        return done("failed", "UploadsFailed", reason=rejected.reason)

    outcome = classify(resume, sub)
    resume = outcome.resume
    status = "parsed_with_unclassified" if resume.leftovers else "parsed"
    bank.store_bank(sub, doc_id, to_bank_items(resume, doc_id), status=status, header_missing=resume.header_missing,
                    unclassified_reason=outcome.unclassified_reason if resume.leftovers else None, claim=claim)
    if resume.leftovers:
        return done(status, "UploadsUnclassified", reason=outcome.unclassified_reason)
    return done(status, "UploadsParsed")


def lambda_handler(event, context):
    """S3 invokes this asynchronously. An error fails the whole event, so Lambda retries it once."""
    dependencies = _from_env()
    owner = getattr(context, "aws_request_id", None)
    return [process_upload(record["s3"]["bucket"]["name"], record["s3"]["object"]["key"], owner=owner,
                           **dependencies)
            for record in event.get("Records", [])]


def _budget_from_env(model_id):
    client = boto3.client("dynamodb")
    config = json.loads(os.environ.get("BEDROCK_PRICING", "{}"))
    rates = {(region, model): ModelPrice(**price)
             for region, models in config.get("regions", {}).items()
             for model, price in models.items()}
    version = config.get("version", "")
    caps = Caps(*(int(os.environ[name]) for name in (
        "COST_CAP_USER_PER_HOUR", "COST_CAP_PLATFORM_PER_HOUR", "COST_CAP_PLATFORM_PER_DAY")))
    return Budget(client, os.environ["TABLE_NAME"], caps=caps, pricing=Pricing(version, rates),
                  pricing_version=version, region=client.meta.region_name, model_id=model_id, caller="parser")


def _from_env():
    settings = Settings.from_env()
    # No SDK retries: every Bedrock call needs its own reservation (JDM-I04).
    bedrock = boto3.client("bedrock-runtime", config=Config(
        read_timeout=settings.timeout_seconds, connect_timeout=5, retries={"total_max_attempts": 1}))
    budget = _budget_from_env(settings.model_id)

    def classify(resume, sub):
        return classify_leftovers(resume, sub=sub, bedrock=bedrock, budget=budget, settings=settings)

    bank = ExperienceBank.from_env()
    return {"bank": bank, "s3": bank.s3, "classify": classify}
