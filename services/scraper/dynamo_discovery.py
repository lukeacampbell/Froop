"""JDM-T12/T13: fenced, resumable Jobicy persistence in the shared DynamoDB table."""
from datetime import datetime, timezone
from decimal import Decimal
import hashlib
import json
import re
import time
import uuid

from boto3.dynamodb.types import TypeDeserializer, TypeSerializer
from botocore.exceptions import ClientError

from froop_keys import (
    MAX_ITEM_BYTES,
    SOURCE_ID,
    check_item,
    discovery_checkpoint,
    jobicy_posting,
    pending_discovery_item,
    recent_postings_gsi1,
    source_meta,
)
from jobicy import CursorRejected, FeedError, normalize_pub_date

RETENTION_SECONDS = 30 * 24 * 60 * 60

_serializer = TypeSerializer()
_deserializer = TypeDeserializer()


def encode(item):
    return {k: _serializer.serialize(v) for k, v in item.items()}


def decode(item):
    return {k: _deserializer.deserialize(v) for k, v in item.items()}


def _utc_iso(epoch):
    return datetime.fromtimestamp(int(epoch), tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _utc_day(epoch):
    return datetime.fromtimestamp(int(epoch), tz=timezone.utc).date()


def _is_whole_number(value):
    return isinstance(value, (int, Decimal)) and not isinstance(value, bool) and int(value) == value


def _needs_sighting_refresh(existing_row, now):
    last_seen = existing_row.get("lastSeenAt")
    expires_at = existing_row.get("expiresAt")
    if not _is_whole_number(last_seen) or not _is_whole_number(expires_at):
        return True
    if int(last_seen) > now:
        return False
    return _utc_day(last_seen) != _utc_day(now)


def _bounded_error_code(exc):
    raw = type(exc).__name__
    if isinstance(exc, ClientError):
        aws_code = exc.response.get("Error", {}).get("Code")
        if isinstance(aws_code, str) and aws_code:
            raw = aws_code
    cleaned = re.sub(r"[^A-Za-z0-9_.-]", "", raw)[:64]
    return cleaned or "DiscoveryError"


def source_meta_item():
    """Catalog Source META item seeded conditionally by the worker (DB-I04 revision 2)."""
    return check_item({
        **source_meta(SOURCE_ID),
        "itemType": "Source",
        "sourceId": SOURCE_ID,
        "provider": "jobicy",
        "visibility": "catalog",
        "displayName": "Jobicy engineering",
        "enabled": True,
    })


class DynamoDiscovery:
    def __init__(self, client, table, *, clock=time.time, lease_seconds=180, interval=3600, log=print):
        self.client, self.table, self.clock = client, table, clock
        self.lease_seconds, self.interval = lease_seconds, interval
        self.log = log
        self.owner = uuid.uuid4().hex
        self.key = encode(discovery_checkpoint())
        meta = source_meta(SOURCE_ID)
        self.source_key = encode({"PK": meta["PK"], "SK": meta["SK"]})

    def ensure_source_meta(self):
        """Seed the catalog Source META item once without overwriting config or health."""
        try:
            self.client.put_item(
                TableName=self.table,
                Item=encode(source_meta_item()),
                ConditionExpression="attribute_not_exists(PK)",
            )
        except ClientError as exc:
            if exc.response["Error"]["Code"] != "ConditionalCheckFailedException":
                raise

    def claim(self):
        now = int(self.clock())
        try:
            result = self.client.update_item(
                TableName=self.table, Key=self.key,
                UpdateExpression="SET leaseOwner=:owner, leaseUntil=:until, itemType=:type",
                ConditionExpression="(attribute_not_exists(leaseUntil) OR leaseUntil <= :now) AND (attribute_not_exists(nextPollAt) OR nextPollAt <= :now)",
                ExpressionAttributeValues=encode({":owner": self.owner, ":until": now + self.lease_seconds,
                                                  ":now": now, ":type": "DiscoveryCheckpoint"}),
                ReturnValues="ALL_NEW")
        except ClientError as exc:
            if exc.response["Error"]["Code"] == "ConditionalCheckFailedException":
                return None
            raise
        return decode(result["Attributes"])

    def fence(self):
        return {"TableName": self.table, "Key": self.key,
                "ConditionExpression": "leaseOwner=:owner AND leaseUntil > :now",
                "ExpressionAttributeValues": encode({":owner": self.owner, ":now": int(self.clock())})}

    def save_state(self, values):
        request = self.fence()
        request["UpdateExpression"] = "SET " + ", ".join(f"#v{i}=:v{i}" for i in range(len(values)))
        request["ExpressionAttributeNames"] = {f"#v{i}": k for i, k in enumerate(values)}
        request["ExpressionAttributeValues"].update(encode({f":v{i}": v for i, v in enumerate(values.values())}))
        if values.get("running") is False and values.get("baselineComplete"):
            # Completion checkpoint and Source health commit atomically (DB-I04 revision 2).
            self.client.transact_write_items(TransactItems=[
                {"Update": request},
                {"Update": {
                    "TableName": self.table,
                    "Key": self.source_key,
                    "UpdateExpression": "SET lastSuccessAt=:now REMOVE lastErrorCode",
                    "ConditionExpression": "attribute_exists(PK)",
                    "ExpressionAttributeValues": encode({":now": values["lastSuccessAt"]}),
                }},
            ])
        else:
            self.client.update_item(**request)

    def record_error(self, error_code):
        """Record a bounded error code on Source META while still lease owner."""
        try:
            self.client.transact_write_items(TransactItems=[
                {"ConditionCheck": self.fence()},
                {"Update": {
                    "TableName": self.table,
                    "Key": self.source_key,
                    "UpdateExpression": "SET lastErrorCode=:code",
                    "ConditionExpression": "attribute_exists(PK)",
                    "ExpressionAttributeValues": encode({":code": error_code}),
                }},
            ])
        except ClientError as exc:
            if exc.response["Error"]["Code"] in ("ConditionalCheckFailedException", "TransactionCanceledException"):
                return
            raise

    def release(self):
        # A timed-out worker must not clear a newer worker's ownership.
        try:
            self.client.update_item(TableName=self.table, Key=self.key,
                UpdateExpression="SET leaseUntil=:zero REMOVE leaseOwner",
                ConditionExpression="leaseOwner=:owner",
                ExpressionAttributeValues=encode({":zero": 0, ":owner": self.owner}))
        except ClientError as exc:
            if exc.response["Error"]["Code"] != "ConditionalCheckFailedException":
                raise

    def persist_page(self, jobs, baseline_complete):
        now = int(self.clock())
        expires_at = now + RETENTION_SECONDS
        items = []
        fallback_keys = set()
        # Validate EVERY item before any page writes. Never silently truncate.
        for job in jobs:
            posting_key = job["postingKey"]
            published_at = normalize_pub_date(job.get("publishedAt"))
            fallback = published_at is None
            if fallback:
                published_at = _utc_iso(now)
                fallback_keys.add(posting_key)
            item = dict(
                job,
                **jobicy_posting(job["jobPostId"]),
                **recent_postings_gsi1(SOURCE_ID, published_at, posting_key),
                itemType="Posting",
                sourceId=SOURCE_ID,
                firstSeenAt=now,
                lastSeenAt=now,
                expiresAt=expires_at,
                publishedAt=published_at,
                availability="advertised",
                jobPostId=str(job["jobPostId"]),
            )
            if fallback:
                item["publishedAtSource"] = "firstSeen"
            else:
                item.pop("publishedAtSource", None)
            try:
                check_item(item)
            except ValueError as exc:
                raise FeedError("Posting exceeds application item limit") from exc
            if len(json.dumps(encode(item), ensure_ascii=False).encode("utf-8")) > MAX_ITEM_BYTES:
                raise FeedError("Posting exceeds application item limit")
            if baseline_complete:
                check_item(dict(pending_discovery_item(SOURCE_ID, posting_key),
                                itemType="PendingDiscovery", postingKey=posting_key, createdAt=now))
            items.append(item)
        # At most 10 postings (300 KiB each), 10 small pending rows, and one fence.
        # Read existing timestamps/expiry strongly; existing rows preserve firstSeenAt,
        # publishedAt, and any existing GSI1 key, and refresh at most once per UTC day.
        new_count = 0
        for offset in range(0, len(items), 10):
            chunk = items[offset:offset + 10]
            result = self.client.batch_get_item(RequestItems={self.table: {
                "Keys": [encode({k: item[k] for k in ("PK", "SK")}) for item in chunk],
                "ConsistentRead": True, "ProjectionExpression": "PK, SK, lastSeenAt, expiresAt"}})
            if result.get("UnprocessedKeys"):
                raise FeedError("DynamoDB read throttled; page will replay")
            existing = {row["PK"]: row for row in (decode(raw) for raw in result["Responses"].get(self.table, []))}
            actions = [{"ConditionCheck": self.fence()}]
            new_keys = []
            chunk_fallbacks = []
            for item in chunk:
                row = existing.get(item["PK"])
                if row is not None:
                    if _needs_sighting_refresh(row, now):
                        actions.append({"Update": {
                            "TableName": self.table,
                            "Key": encode({k: item[k] for k in ("PK", "SK")}),
                            "UpdateExpression": "SET lastSeenAt=:now, expiresAt=:expires",
                            "ConditionExpression": "attribute_exists(PK)",
                            "ExpressionAttributeValues": encode({":now": now, ":expires": expires_at})}})
                else:
                    posting_key = item["postingKey"]
                    new_keys.append(posting_key)
                    if posting_key in fallback_keys:
                        chunk_fallbacks.append(posting_key)
                    actions.append({"Put": {"TableName": self.table, "Item": encode(item),
                                            "ConditionExpression": "attribute_not_exists(PK)"}})
                    if baseline_complete:
                        pending = dict(pending_discovery_item(SOURCE_ID, posting_key),
                                       itemType="PendingDiscovery", postingKey=posting_key, createdAt=now)
                        actions.append({"Put": {"TableName": self.table, "Item": encode(pending),
                                                "ConditionExpression": "attribute_not_exists(PK)"}})
            if len(actions) > 1:
                self.client.transact_write_items(TransactItems=actions, ClientRequestToken=uuid.uuid4().hex)
            for posting_key in chunk_fallbacks:
                self.log(json.dumps({
                    "component": "jobicy_discovery", "level": "WARNING",
                    "event": "pubdate_fallback", "sourceId": SOURCE_ID, "postingKey": posting_key,
                }))
            for posting_key in new_keys:
                self.log(json.dumps({
                    "component": "jobicy_discovery", "event": "posting_discovered",
                    "sourceId": SOURCE_ID, "postingKey": posting_key, "baseline": not baseline_complete,
                }))
            new_count += len(new_keys)
        return new_count

    def run(self, feed, *, max_pages=10, remaining_ms=lambda: 120000):
        state = self.claim()
        if state is None:
            return {"status": "busy_or_cooldown", "sourceId": SOURCE_ID, "pages": 0, "newPostings": 0}
        pages = 0
        new_postings = 0
        try:
            self.ensure_source_meta()
            baseline = bool(state.get("baselineComplete", False))
            now = int(self.clock())
            if not state.get("running") or now - int(state.get("startedAt", 0)) >= 23 * 3600:
                state.update(cursor=None, cursorHashes=[], startedAt=now, running=True, nextPollAt=0)
                self.save_state({k: state[k] for k in ("cursor", "cursorHashes", "startedAt", "running", "nextPollAt")})
            while pages < max_pages and remaining_ms() >= 60000:
                cursor = state.get("cursor")
                try:
                    jobs, next_cursor = feed.fetch(cursor)
                except CursorRejected:
                    # Reset durably before fetching again, without resetting the
                    # baseline or posting history. Other HTTP errors must fail.
                    state.update(cursor=None, cursorHashes=[], startedAt=int(self.clock()))
                    self.save_state({k: state[k] for k in ("cursor", "cursorHashes", "startedAt")})
                    jobs, next_cursor = feed.fetch(None)
                hashes = list(state.get("cursorHashes", []))
                if next_cursor:
                    digest = hashlib.sha256(next_cursor.encode()).hexdigest()
                    if digest in hashes or len(hashes) >= 1000:
                        raise FeedError("Pagination cycle or traversal safety limit")
                    hashes.append(digest)
                new_postings += self.persist_page(jobs, baseline)
                finished = next_cursor is None
                now = int(self.clock())
                update = dict(cursor=next_cursor, cursorHashes=[] if finished else hashes,
                              running=not finished, baselineComplete=baseline or finished,
                              # One fresh pass per UTC interval bucket avoids
                              # skipping the next hourly tick due to run duration
                              # or a few seconds of scheduler delivery jitter.
                              nextPollAt=(int(state["startedAt"]) // self.interval + 1) * self.interval if finished else 0,
                              lastSuccessAt=now)
                self.save_state(update)
                state.update(update)
                pages += 1
                if finished:
                    return {"status": "complete", "sourceId": SOURCE_ID, "pages": pages,
                            "baselineComplete": True, "newPostings": new_postings}
            return {"status": "checkpointed", "sourceId": SOURCE_ID, "pages": pages,
                    "baselineComplete": baseline, "newPostings": new_postings}
        except Exception as exc:
            try:
                self.record_error(_bounded_error_code(exc))
            except Exception:
                pass
            raise
        finally:
            self.release()
