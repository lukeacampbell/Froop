"""SQS entry point for the Jobicy discovery Lambda (JDM-T12)."""
import json
import os
import time

import boto3
from botocore.config import Config

from dynamo_discovery import DynamoDiscovery
from froop_keys import SOURCE_ID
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


def lambda_handler(event, context):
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
    for record in event["Records"]:
        try:
            result = process(record, context, DynamoDiscovery(dynamo, table, lease_seconds=lease, interval=interval),
                             JobicyClient(), sqs, queue, max_pages)
            processed += 1
            postings_found += int(result.get("newPostings", 0))
            print(json.dumps({"component": "jobicy_discovery", "sourceId": SOURCE_ID, **result}))
        except Exception as exc:
            # No exception text, cursor, payload, description or user data in logs.
            print(json.dumps({"component": "jobicy_discovery", "sourceId": SOURCE_ID,
                              "status": "failed", "errorType": type(exc).__name__}))
            failures.append({"itemIdentifier": record["messageId"]})
    if processed:
        print(json.dumps({"_aws": {"Timestamp": time.time_ns() // 1000000,
            "CloudWatchMetrics": [{"Namespace": "Froop/Discovery", "Dimensions": [["FunctionName"]],
                "Metrics": [{"Name": "PostingsFound", "Unit": "Count"}]}]},
            "FunctionName": context.function_name, "sourceId": SOURCE_ID, "PostingsFound": postings_found}))
    if failures:
        print(json.dumps({"_aws": {"Timestamp": time.time_ns() // 1000000,
            "CloudWatchMetrics": [{"Namespace": "Froop/Discovery", "Dimensions": [["FunctionName"]],
                "Metrics": [{"Name": "FailedRecords", "Unit": "Count"}]}]},
            "FunctionName": context.function_name, "sourceId": SOURCE_ID, "FailedRecords": len(failures)}))
    return {"batchItemFailures": failures}
