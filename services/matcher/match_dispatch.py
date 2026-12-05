"""JDM-I02: publish references for durable pending new-match work."""
import argparse
import json
import time

import boto3
from botocore.exceptions import ClientError

from froop_keys import work
from jobicy_postings import _encode


def send_pending_reference(client, table, sqs, queue_url, sub, work_id, *, clock=time.time):
    """A confirmed SQS send can be duplicated if its subsequent database update is lost."""
    key = _encode(work(sub, work_id))
    item = client.get_item(TableName=table, Key=key, ConsistentRead=True).get("Item", {})
    if (item.get("workType") != {"S": "new_match"} or item.get("state") != {"S": "pending"}
            or item.get("discoveryOrigin") == {"S": "subscription_backfill"}
            or item.get("workId") != {"S": work_id} or "matchQueueSentAt" in item):
        return False
    request, generation = item["requestId"], item["generation"]
    message = {"schemaVersion": 1, "sub": sub, "workId": work_id}
    sqs.send_message(QueueUrl=queue_url, MessageBody=json.dumps(message))
    try:
        client.update_item(
            TableName=table, Key=key, UpdateExpression="SET matchQueueSentAt = :now",
            ConditionExpression=("workType = :kind AND #s = :pending AND requestId = :request "
                                 "AND generation = :generation AND attribute_not_exists(matchQueueSentAt)"),
            ExpressionAttributeNames={"#s": "state"},
            ExpressionAttributeValues={**_encode({":now": int(clock()), ":kind": "new_match", ":pending": "pending"}),
                                       ":request": request, ":generation": generation})
    except ClientError as exc:
        # A consumer may already have claimed the work, or a concurrent sender confirmed it.
        if exc.response["Error"]["Code"] != "ConditionalCheckFailedException":
            raise
    return True


def recover_pending_page(client, table, sqs, queue_url, *, cursor=None, page_size=100):
    """DB-AP16: scan one bounded page and only advance after every candidate is handled."""
    if not 1 <= page_size <= 100:
        raise ValueError("page_size must be between 1 and 100")
    scan = {"TableName": table, "Limit": page_size, "ProjectionExpression": "PK, SK, workId",
            "FilterExpression": ("(attribute_not_exists(discoveryOrigin) OR discoveryOrigin <> :backfill) AND "
                                 "itemType = :work AND workType = :kind AND #s = :pending "
                                 "AND attribute_not_exists(matchQueueSentAt)"),
            "ExpressionAttributeNames": {"#s": "state"},
            "ExpressionAttributeValues": _encode({":work": "Work", ":backfill": "subscription_backfill", ":kind": "new_match", ":pending": "pending"})}
    if cursor:
        scan["ExclusiveStartKey"] = cursor
    page = client.scan(**scan)
    for row in page["Items"]:
        sub = row["PK"]["S"].removeprefix("USER#")
        work_id = row["workId"]["S"]
        if _encode(work(sub, work_id)) != {"PK": row["PK"], "SK": row["SK"]}:
            raise ValueError("Unexpected new-match work key")
        send_pending_reference(client, table, sqs, queue_url, sub, work_id)
    return page.get("LastEvaluatedKey")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--table", required=True)
    parser.add_argument("--queue-url", required=True)
    args = parser.parse_args()
    db = boto3.client("dynamodb", region_name="us-east-1")
    sqs = boto3.client("sqs", region_name="us-east-1")
    cursor = None
    while True:
        cursor = recover_pending_page(db, args.table, sqs, args.queue_url, cursor=cursor)
        if not cursor:
            break
