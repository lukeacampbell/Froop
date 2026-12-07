"""Commit first-enrollment Jobicy work for the scheduled worker to dispatch (JDM-T13)."""
from datetime import datetime
from decimal import Decimal
import time

from froop_keys import JOBICY_SOURCE_ID, check_item, posting, settings, subscription, work
from discovery_fanout import _read, filter_condition, new_match_work
from jobicy_postings import _encode, query_recent_eligible_postings


def _epoch(created_at):
    if isinstance(created_at, str):
        stamp = datetime.fromisoformat(created_at)
        if stamp.tzinfo is None:
            raise ValueError("Subscription createdAt requires a timezone")
        return int(stamp.timestamp())
    if type(created_at) not in (int, Decimal) or int(created_at) != created_at:
        raise ValueError("Expected a subscription timestamp")
    return int(created_at)


def _posting_condition(table, row, now):
    values = {":now": now, ":available": "advertised", ":type": "Posting", ":provider": "jobicy"}
    conditions = ["expiresAt > :now", "availability = :available", "itemType = :type", "provider = :provider"]
    names = {}
    for field in ("publishedAt", "title", "location"):
        names["#" + field] = field
        if field in row:
            conditions.append(f"#{field} = :{field}")
            values[":" + field] = row[field]
        else:
            conditions.append(f"attribute_not_exists(#{field})")
    return {"TableName": table, "Key": _encode(posting(row["postingKey"])),
            "ConditionExpression": " AND ".join(conditions), "ExpressionAttributeNames": names,
            "ExpressionAttributeValues": _encode(values)}


def backfill_subscription(client, table, sub, created_at, *, clock=time.time, page_size=50):
    """Return the selected posting keys. Pass the original Subscription.createdAt on retries.

    No current enrollment/settings returns [] without a receipt; a later sweep can retry once settings exist. DynamoDB contention or a stale candidate
    fails the attempt without partial work; callers may replay the same enrollment.
    """
    member = subscription(sub, JOBICY_SOURCE_ID)
    member_key = {k: member[k] for k in ("PK", "SK")}
    membership = _read(client, table, member_key)
    if (not membership or membership.get("createdAt") != created_at
            or membership.get("itemType") != "Subscription" or membership.get("sourceId") != JOBICY_SOURCE_ID):
        return []
    receipt_id = "backfill:" + JOBICY_SOURCE_ID
    receipt_key = work(sub, receipt_id)
    receipt = _read(client, table, receipt_key)
    if receipt and receipt.get("subscriptionCreatedAt") == created_at:
        return receipt["postingKeys"]
    prefs = _read(client, table, settings(sub))
    if prefs is None:
        return []
    rows = query_recent_eligible_postings(client, table, prefs, now=clock(), window_end=_epoch(created_at),
                                          page_size=page_size)
    selected = [row["postingKey"] for row in rows]
    now = int(clock())
    receipt = dict(receipt_key, itemType="Work", workId=receipt_id, workType="subscription_backfill",
                   state="complete", subscriptionCreatedAt=created_at, postingKeys=selected, createdAt=now)
    # Three fixed actions plus two per selected posting: at most 53 transaction actions.
    actions = [
        {"ConditionCheck": {"TableName": table, "Key": _encode(member_key),
                            "ConditionExpression": "createdAt = :at AND itemType = :kind AND sourceId = :source",
                            "ExpressionAttributeValues": _encode({":at": created_at, ":kind": "Subscription",
                                                                  ":source": JOBICY_SOURCE_ID})}},
        {"ConditionCheck": filter_condition(table, sub, prefs)},
        {"Put": {"TableName": table, "Item": _encode(check_item(receipt)),
                 "ConditionExpression": "attribute_not_exists(PK) OR subscriptionCreatedAt <> :at",
                 "ExpressionAttributeValues": _encode({":at": created_at})}},
    ]
    if rows:
        records = [new_match_work(sub, key, now) for key in selected]
        gets = [{"Get": {"TableName": table, "Key": _encode(work(sub, record["workId"])),
                         "ProjectionExpression": "PK"}} for record in records]
        existing = client.transact_get_items(TransactItems=gets)["Responses"]
        for row, record, found in zip(rows, records, existing, strict=True):
            actions.append({"ConditionCheck": _posting_condition(table, row, now)})
            if found.get("Item"):
                actions.append({"ConditionCheck": {"TableName": table, "Key": _encode(work(sub, record["workId"])),
                                                  "ConditionExpression": "attribute_exists(PK)"}})
            else:
                record["discoveryOrigin"] = "subscription_backfill"
                actions.append({"Put": {"TableName": table, "Item": _encode(check_item(record)),
                                        "ConditionExpression": "attribute_not_exists(PK)"}})
    client.transact_write_items(TransactItems=actions)
    return selected
