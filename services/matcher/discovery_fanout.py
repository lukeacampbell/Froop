"""JDM-T02: materialize one subscriber page of durable work for a pending discovery."""
import argparse
import json
import time

import boto3
from botocore.exceptions import ClientError

from froop_keys import (JOBICY_SOURCE_ID, check_item, pending_discovery_item, posting, settings,
                        subscribers_gsi1pk, subscription, work)
from match_dispatch import send_pending_reference
from jobicy_postings import _decode, _encode, load_posting_for_pending, matches_user_filters


def _read(client, table, key):
    item = client.get_item(TableName=table, Key=_encode(key), ConsistentRead=True).get("Item")
    return _decode(item) if item else None


def new_match_work(sub, key, now):
    work_id = f"new:{key}"
    return dict(work(sub, work_id), itemType="Work", workType="new_match", reason="new_match",
                  workId=work_id, requestId=work_id, generation=1, postingKey=key, sourceId=JOBICY_SOURCE_ID,
                  state="pending", createdAt=now, attemptCount=0, leaseGeneration=0)


def filter_condition(table, sub, prefs):
    # Compare the filter fields themselves, including missing fields on older settings.
    conditions = ["attribute_exists(PK)"]
    values = {}
    for field in ("titleIncludes", "titleExcludes", "locationIncludes"):
        if field in prefs:
            conditions.append(f"{field} = :{field}")
            values[f":{field}"] = prefs[field]
        else:
            conditions.append(f"attribute_not_exists({field})")
    guard = {"TableName": table, "Key": _encode(settings(sub)), "ConditionExpression": " AND ".join(conditions)}
    if values:
        guard["ExpressionAttributeValues"] = _encode(values)
    return guard


def _admit(client, table, marker_guard, row, sub, member_key, clock):
    prefs = _read(client, table, settings(sub))
    if not matches_user_filters(row, prefs):
        return
    key = row["postingKey"]
    now = int(clock())
    record = new_match_work(sub, key, now)
    work_id = record["workId"]
    checks = [
        {"ConditionCheck": marker_guard},
        {"ConditionCheck": {"TableName": table, "Key": _encode(posting(key)),
                            "ConditionExpression": "expiresAt > :now AND availability = :advertised",
                            "ExpressionAttributeValues": _encode({":now": now, ":advertised": "advertised"})}},
        {"ConditionCheck": {"TableName": table, "Key": member_key,
                            "ConditionExpression": "itemType = :kind AND sourceId = :source",
                            "ExpressionAttributeValues": _encode({":kind": "Subscription", ":source": JOBICY_SOURCE_ID})}},
    ]
    checks.append({"ConditionCheck": filter_condition(table, sub, prefs)})
    checks.append({"Put": {"TableName": table, "Item": _encode(check_item(record)),
                           "ConditionExpression": "attribute_not_exists(PK)"}})
    try:
        client.transact_write_items(TransactItems=checks)
    except ClientError as exc:
        if exc.response["Error"]["Code"] == "TransactionCanceledException":
            codes = [r.get("Code") for r in exc.response.get("CancellationReasons", [])]
            # DynamoDB returns reasons in action order: marker, posting, membership, settings, work.
            # An unsubscribed GSI candidate or previously admitted work needs no write.
            if (len(codes) == 5 and all(c in ("None", "ConditionalCheckFailed") for c in codes)
                    and codes[:2] == ["None", "None"]
                    and (codes[2] == "ConditionalCheckFailed" or codes[4] == "ConditionalCheckFailed")):
                if codes[2:4] == ["None", "None"]:
                    return work_id  # Already admitted; its queue send may still be outstanding.
                return None
        raise
    return work_id


def fanout_pending_page(client, table, posting_key, *, page_size=50, clock=time.time, log=print, sqs=None, queue_url=None):
    """Return more, complete, posting_expired, or already_handled. Retry transient failures."""
    if (sqs is None) != (queue_url is None):
        raise ValueError("Supply both sqs and queue_url to enable dispatch")
    if not 1 <= page_size <= 100:
        raise ValueError("page_size must be between 1 and 100")
    pending_key = pending_discovery_item(JOBICY_SOURCE_ID, posting_key)
    marker = _read(client, table, pending_key)
    if marker is None:
        return "already_handled"
    if marker["itemType"] != "PendingDiscovery" or marker["postingKey"] != posting_key:
        raise ValueError("Unexpected pending discovery")
    cursor = marker.get("subscriberCursor")
    condition = "createdAt = :created AND itemType = :kind"
    values = {":created": marker["createdAt"], ":kind": "PendingDiscovery"}
    if cursor:
        condition += " AND subscriberCursor = :cursor"
        values[":cursor"] = cursor
    else:
        condition += " AND attribute_not_exists(subscriberCursor)"
    guard = {"TableName": table, "Key": _encode(pending_key), "ConditionExpression": condition,
             "ExpressionAttributeValues": _encode(values)}
    checked_at = int(clock())
    status, row = load_posting_for_pending(client, table, posting_key, now=checked_at)
    if status == "posting_expired":
        # Record the terminal result before acknowledgement, including on interrupted retries.
        log(json.dumps({"event": "posting_expired", "postingKey": posting_key, "sourceId": JOBICY_SOURCE_ID,
                        "_aws": {"Timestamp": checked_at * 1000, "CloudWatchMetrics": [
                            {"Namespace": "Froop/Matcher", "Dimensions": [["sourceId"]],
                             "Metrics": [{"Name": "ExpiredPostings", "Unit": "Count"}]}]},
                        "ExpiredPostings": 1}))
        # A concurrent sighting can refresh a posting between the read and acknowledgement.
        invalid = {"TableName": table, "Key": _encode(posting(posting_key)),
                   "ConditionExpression": ("attribute_not_exists(PK) OR attribute_not_exists(expiresAt) "
                                           "OR expiresAt <= :now OR availability <> :available "
                                           "OR attribute_not_exists(availability) OR provider <> :provider "
                                           "OR itemType <> :type"),
                   "ExpressionAttributeValues": _encode({":now": checked_at, ":available": "advertised",
                                                       ":provider": "jobicy", ":type": "Posting"})}
        client.transact_write_items(TransactItems=[{"ConditionCheck": invalid}, {"Delete": guard}])
        return status
    query = {"TableName": table, "IndexName": "GSI1", "KeyConditionExpression": "GSI1PK = :source",
             "ExpressionAttributeValues": _encode({":source": subscribers_gsi1pk(JOBICY_SOURCE_ID)}),
             "ProjectionExpression": "PK, SK", "Limit": page_size}
    if cursor:
        query["ExclusiveStartKey"] = _encode(cursor)
    page = client.query(**query)
    for member in page["Items"]:
        sub = member["PK"]["S"].removeprefix("USER#")
        canonical = subscription(sub, JOBICY_SOURCE_ID)
        if member != _encode({k: canonical[k] for k in ("PK", "SK")}):
            raise ValueError("Unexpected key on the Jobicy subscriber index")
        work_id = _admit(client, table, guard, row, sub, member, clock)
        if work_id and sqs is not None:
            send_pending_reference(client, table, sqs, queue_url, sub, work_id, clock=clock)
    if page.get("LastEvaluatedKey"):
        guard["ExpressionAttributeValues"][":next"] = {"M": page["LastEvaluatedKey"]}
        client.update_item(**guard, UpdateExpression="SET subscriberCursor = :next")
        return "more"
    client.delete_item(**guard)
    return "complete"


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--table", required=True)
    parser.add_argument("--posting-key", required=True)
    parser.add_argument("--queue-url", help="send references to the match queue after admission")
    args = parser.parse_args()
    db = boto3.client("dynamodb", region_name="us-east-1")
    sqs = boto3.client("sqs", region_name="us-east-1") if args.queue_url else None
    while fanout_pending_page(db, args.table, args.posting_key, sqs=sqs, queue_url=args.queue_url) == "more":
        pass
