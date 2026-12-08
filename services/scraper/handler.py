"""SQS entry point for the Jobicy discovery Lambda (JDM-T12)."""
import json
import os
import time

import boto3
from botocore.config import Config

from dynamo_discovery import DynamoDiscovery
from froop_keys import SOURCE_ID
from froop_logging import Logger, emit_metric
from jobicy import JobicyClient


def process(record, context, store, feed, sqs, queue_url, max_pages):
    message = json.loads(record["body"])
    if message != {"schemaVersion": 1, "sourceId": SOURCE_ID}:
        raise ValueError("Unsupported discovery message")
    result = store.run(feed, max_pages=max_pages, remaining_ms=context.get_remaining_time_in_millis)
    if result["status"] == "checkpointed":
        # State is durable and lease released before publishing continuation.
        # A failed send retries the original SQS message; hourly ticks also recover.
        sqs.send_message(QueueUrl=queue_url, MessageBody=json.dumps(message), DelaySeconds=2)
    return result


def lambda_handler(event, context, out=None):
    table, queue = os.environ["TABLE_NAME"], os.environ["SCRAPE_QUEUE_URL"]
    max_pages = int(os.environ.get("DISCOVERY_MAX_PAGES", "10"))
    lease = int(os.environ.get("DISCOVERY_LEASE_SECONDS", "180"))
    interval = int(os.environ.get("DISCOVERY_INTERVAL_SECONDS", "3600"))
    if not 1 <= max_pages <= 20 or lease < 180 or interval < 3600:
        raise ValueError("Invalid discovery configuration")
    remaining_fn = getattr(context, "get_remaining_time_in_millis", None)
    if callable(remaining_fn):
        remaining = remaining_fn()
        if isinstance(remaining, (int, float)) and not isinstance(remaining, bool) and lease * 1000 <= remaining:
            raise ValueError("Discovery lease must outlast Lambda timeout")
    config = Config(connect_timeout=3, read_timeout=5, retries={"mode": "standard", "total_max_attempts": 3})
    dynamo = boto3.client("dynamodb", config=config)
    sqs = boto3.client("sqs", config=config)
    failures = []
    processed = 0
    postings_found = 0
    log = Logger("scraper", out=out).bind(sourceId=SOURCE_ID).for_request(context)
    for record in event["Records"]:
        try:
            result = process(record, context, DynamoDiscovery(dynamo, table, lease_seconds=lease, interval=interval),
                             JobicyClient(), sqs, queue, max_pages)
            processed += 1
            postings_found += int(result.get("newPostings", 0))
            log.info("jobicy_discovery", **result)
        except Exception as exc:
            # No exception text, cursor, payload, description or user data in logs: type and file:line only.
            log.error("jobicy_discovery_failed", exc=exc, status="failed")
            failures.append({"itemIdentifier": record["messageId"]})
    if processed:
        # OPS-T08 standard metric, published without dimensions (the dashboard reads it that way).
        emit_metric("PostingsFound", postings_found, out=out)
    if failures:
        # The scrape-error alarm (infra/modules/ingestion) reads FailedRecords by FunctionName.
        emit_metric("FailedRecords", len(failures), namespace="Froop/Discovery", unit="Count",
                    dimensions={"FunctionName": context.function_name}, out=out)
    return {"batchItemFailures": failures}
