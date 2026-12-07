"""JDM-I02: publish references for durable pending new-match work."""
import argparse
from datetime import datetime, timezone
from decimal import Decimal
import hashlib
import json
import time

import boto3
from botocore.exceptions import ClientError

from froop_keys import work
from jobicy_postings import _decode, _encode


def send_pending_reference(client, table, sqs, queue_url, sub, work_id, *, clock=time.time):
    """A confirmed SQS send can be duplicated if its subsequent database update is lost."""
    key = _encode(work(sub, work_id))
    item = client.get_item(TableName=table, Key=key, ConsistentRead=True).get("Item", {})
    if (item.get("workType") != {"S": "new_match"} or item.get("state") != {"S": "pending"}
            or item.get("workId") != {"S": work_id} or "matchQueueSentAt" in item):
        return False
    request, generation = item["requestId"], item["generation"]
    message = {"schemaVersion": 1, "sub": sub, "workId": work_id}
    sqs.send_message(QueueUrl=queue_url, MessageBody=json.dumps(message))
    try:
        client.update_item(
            TableName=table, Key=key, UpdateExpression="SET matchQueueSentAt = :now",
            ConditionExpression=("workType = :kind AND #s = :pending AND requestId = :request "
                                 "AND generation = :generation AND leaseGeneration = :fence "
                                 "AND attribute_not_exists(matchQueueSentAt)"),
            ExpressionAttributeNames={"#s": "state"},
            ExpressionAttributeValues={**_encode({":now": int(clock()), ":kind": "new_match", ":pending": "pending"}),
                                       ":request": request, ":generation": generation, ":fence": item["leaseGeneration"]})
    except ClientError as exc:
        # A consumer may already have claimed the work, or a concurrent sender confirmed it.
        if exc.response["Error"]["Code"] != "ConditionalCheckFailedException":
            raise
    return True


def _resume(client, table, row, key, current_doc_id, now):
    state = row["state"]
    if state == "waiting_bank" and not current_doc_id(row["PK"].removeprefix("USER#")):
        return False
    guard = ("itemType = :work AND workType = :kind AND #s = :old AND requestId = :request "
             "AND generation = :generation AND leaseGeneration = :fence")
    values = {":work": "Work", ":kind": "new_match", ":old": state, ":request": row["requestId"],
              ":generation": row["generation"], ":fence": row["leaseGeneration"], ":pending": "pending"}
    if state == "ranking":
        guard += " AND leaseUntil <= :now"
        values[":now"] = now
    elif state == "deferred_budget":
        guard += " AND nextAttemptAt = :due"
        values[":due"] = row["nextAttemptAt"]
    try:
        client.update_item(TableName=table, Key=key, ConditionExpression=guard,
                           UpdateExpression=("SET #s = :pending REMOVE matchQueueSentAt, leaseOwner, leaseUntil, "
                                             "nextAttemptAt, errorCode"),
                           ExpressionAttributeNames={"#s": "state"}, ExpressionAttributeValues=_encode(values))
    except ClientError as exc:
        if exc.response["Error"]["Code"] == "ConditionalCheckFailedException":
            return False
        raise
    return True


def _due_time(row):
    if row["state"] == "deferred_budget":
        return datetime.fromisoformat(row["nextAttemptAt"]).timestamp()
    return row["leaseUntil"] if row["state"] == "ranking" else row["createdAt"]


def _ordered_candidates(items):
    candidates = []
    for item in items:
        row = _decode(item)
        try:
            sub = row["PK"].removeprefix("USER#")
            key = work(sub, row["workId"])
            if key != {"PK": row["PK"], "SK": row["SK"]} or not row["workId"].startswith("new:"):
                raise ValueError("unexpected work key")
            if not isinstance(row["requestId"], str) or not row["requestId"]:
                raise ValueError("missing request identity")
            for field in ("leaseGeneration", "generation"):
                value = row[field]
                if not isinstance(value, Decimal) or value < 0 or value != value.to_integral_value():
                    raise ValueError("invalid generation")
            due = _due_time(row)
            if not isinstance(due, (Decimal, float)):
                raise ValueError("invalid due time")
        except (KeyError, ValueError, TypeError, AttributeError, OverflowError, OSError):
            # Correlate repeat sightings without copying a malformed user-controlled key to logs.
            identity = json.dumps([str(row.get("PK")), str(row.get("SK"))]).encode()
            print(json.dumps({"event": "matcher_recovery_invalid_row",
                              "keyHash": hashlib.sha256(identity).hexdigest()}))
            continue
        candidates.append((due, row, sub, key))
    return sorted(candidates, key=lambda candidate: candidate[0])


def recover_pending_page(client, table, sqs, queue_url, *, cursor=None, page_size=100,
                         current_doc_id=None, clock=time.time):
    """Scan one bounded page. Supply EB-I03 current_doc_id to resume parked and expired work too."""
    if not 1 <= page_size <= 100:
        raise ValueError("page_size must be between 1 and 100")
    now = int(clock())
    eligible = "#s = :pending AND attribute_not_exists(matchQueueSentAt)"
    values = {":work": "Work", ":kind": "new_match", ":pending": "pending"}
    if current_doc_id is not None:
        eligible = (f"({eligible}) OR #s = :waiting OR (#s = :ranking AND leaseUntil <= :now)"
                     " OR (#s = :deferred AND nextAttemptAt <= :reset)")
        values.update({":waiting": "waiting_bank", ":ranking": "ranking", ":deferred": "deferred_budget",
                       ":now": now, ":reset": datetime.fromtimestamp(now, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")})
    scan = {"TableName": table, "Limit": page_size,
            "ProjectionExpression": "PK, SK, workId, #s, createdAt, leaseUntil, nextAttemptAt, requestId, generation, leaseGeneration",
            "FilterExpression": f"itemType = :work AND workType = :kind AND ({eligible})",
            "ExpressionAttributeNames": {"#s": "state"},
            "ExpressionAttributeValues": _encode(values)}
    if cursor:
        scan["ExclusiveStartKey"] = cursor
    page = client.scan(**scan)
    for _, row, sub, key in _ordered_candidates(page["Items"]):
        work_id = row["workId"]
        if row["state"] == "pending" or _resume(client, table, row, _encode(key), current_doc_id, now):
            send_pending_reference(client, table, sqs, queue_url, sub, work_id, clock=clock)
    return page.get("LastEvaluatedKey")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--table", required=True)
    parser.add_argument("--queue-url", required=True)
    args = parser.parse_args()
    from experience_bank import ExperienceBank

    table = boto3.resource("dynamodb", region_name="us-east-1").Table(args.table)
    bank = ExperienceBank(table, None, None)
    db = boto3.client("dynamodb", region_name="us-east-1")
    sqs = boto3.client("sqs", region_name="us-east-1")
    cursor = None
    while True:
        cursor = recover_pending_page(db, args.table, sqs, args.queue_url, cursor=cursor,
                                      current_doc_id=bank.current_doc_id)
        if not cursor:
            break
