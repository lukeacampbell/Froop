"""One-time Jobicy revision 1 pending-work migration. See infra/README.md."""
import argparse
import json

import boto3
from froop_keys import LEGACY_PENDING_PARTITION, SOURCE_ID, pending_discovery, pending_discovery_item, posting

from dynamo_discovery import decode, encode


def reconcile(client, table, *, apply=False, page_size=100):
    """Read the base table after the legacy writer and pending consumers have drained."""
    scan = dict(TableName=table, ConsistentRead=True, Limit=page_size,
                FilterExpression="GSI1PK = :legacy",
                ExpressionAttributeValues=encode({":legacy": LEGACY_PENDING_PARTITION}),
                ProjectionExpression="PK, SK, postingKey, firstSeenAt, discoveryStatus, GSI1PK, GSI1SK, sourceId")
    found = converted = 0
    while True:
        page = client.scan(**scan)
        for raw in page["Items"]:
            row = decode(raw)
            job = row["postingKey"]
            key = posting(job)
            marker = pending_discovery(job)
            expected = {**key, **marker, "sourceId": SOURCE_ID, "discoveryStatus": "pending"}
            if (not job.startswith("jobicy.") or any(row.get(k) != v for k, v in expected.items())
                    or "N" not in raw.get("firstSeenAt", {}) or row["firstSeenAt"] != int(row["firstSeenAt"])):
                raise ValueError(f"Inconsistent legacy marker on {row['PK']}; inspect before continuing")
            found += 1
            if apply:
                migrate_marker(client, table, key, job, marker, row["firstSeenAt"])
                converted += 1
        if not page.get("LastEvaluatedKey"):
            return {"legacy_markers": found, "converted": converted}
        scan["ExclusiveStartKey"] = page["LastEvaluatedKey"]


def migrate_marker(client, table, key, job, marker, created):
    pending_key = pending_discovery_item(SOURCE_ID, job)
    client.transact_write_items(TransactItems=[
        {"Update": {
            "TableName": table, "Key": encode(key),
            "ConditionExpression": ("GSI1PK=:pk AND GSI1SK=:sk AND discoveryStatus=:pending "
                                    "AND firstSeenAt=:created AND postingKey=:job AND sourceId=:source"),
            "UpdateExpression": "REMOVE discoveryStatus, GSI1PK, GSI1SK",
            "ExpressionAttributeValues": encode({":pk": marker["GSI1PK"], ":sk": marker["GSI1SK"],
                                                ":pending": "pending", ":created": created,
                                                ":job": job, ":source": SOURCE_ID})}},
        {"Update": {
            "TableName": table, "Key": encode(pending_key),
            "ConditionExpression": ("attribute_not_exists(PK) OR (itemType=:type AND postingKey=:job "
                                    "AND attribute_type(createdAt,:number) AND attribute_not_exists(expiresAt))"),
            "UpdateExpression": "SET itemType=:type, postingKey=:job, createdAt=if_not_exists(createdAt,:created)",
            "ExpressionAttributeValues": encode({":type": "PendingDiscovery", ":job": job,
                                                ":created": created, ":number": "N"})}},
    ])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--table", required=True)
    parser.add_argument("--apply", action="store_true", help="convert outstanding markers")
    args = parser.parse_args()
    db = boto3.client("dynamodb", region_name="us-east-1")
    print(json.dumps(reconcile(db, args.table, apply=args.apply)))
