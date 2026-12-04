"""JDM-T12: fenced, resumable Jobicy persistence in the shared DynamoDB table."""
import hashlib
import json
import time
import uuid

from boto3.dynamodb.types import TypeDeserializer, TypeSerializer
from botocore.exceptions import ClientError

from froop_keys import discovery_checkpoint, jobicy_posting, pending_discovery_item, SOURCE_ID
from jobicy import CursorRejected, FeedError

_serializer = TypeSerializer()
_deserializer = TypeDeserializer()


def encode(item):
    return {k: _serializer.serialize(v) for k, v in item.items()}


def decode(item):
    return {k: _deserializer.deserialize(v) for k, v in item.items()}


class DynamoDiscovery:
    def __init__(self, client, table, *, clock=time.time, lease_seconds=180, interval=3600):
        self.client, self.table, self.clock = client, table, clock
        self.lease_seconds, self.interval = lease_seconds, interval
        self.owner = uuid.uuid4().hex
        self.key = encode(discovery_checkpoint())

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
        self.client.update_item(**request)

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
        items = []
        # Validate EVERY item before any page writes. Never silently truncate.
        for job in jobs:
            item = dict(job, **jobicy_posting(job["jobPostId"]), itemType="Posting",
                        sourceId=SOURCE_ID, firstSeenAt=now, lastSeenAt=now,
                        availability="advertised", jobPostId=str(job["jobPostId"]))
            if len(json.dumps(encode(item), ensure_ascii=False).encode("utf-8")) > 300 * 1024:
                raise FeedError("Posting exceeds application item limit")
            items.append(item)
        # At most 10 postings (300 KiB each), 10 small pending rows, and one fence.
        # Read just keys; existing rows get only a last-seen update. In particular,
        # replay must never recreate a pending row acknowledged by a consumer.
        for offset in range(0, len(items), 10):
            chunk = items[offset:offset + 10]
            result = self.client.batch_get_item(RequestItems={self.table: {
                "Keys": [encode({k: item[k] for k in ("PK", "SK")}) for item in chunk],
                "ConsistentRead": True, "ProjectionExpression": "PK, SK"}})
            if result.get("UnprocessedKeys"):
                raise FeedError("DynamoDB read throttled; page will replay")
            existing = {item["PK"]["S"] for item in result["Responses"].get(self.table, [])}
            actions = [{"ConditionCheck": self.fence()}]
            for item in chunk:
                if item["PK"] in existing:
                    actions.append({"Update": {
                        "TableName": self.table,
                        "Key": encode({k: item[k] for k in ("PK", "SK")}),
                        "UpdateExpression": "SET lastSeenAt=:now",
                        "ConditionExpression": "attribute_exists(PK)",
                        "ExpressionAttributeValues": encode({":now": now})}})
                else:
                    actions.append({"Put": {"TableName": self.table, "Item": encode(item),
                                            "ConditionExpression": "attribute_not_exists(PK)"}})
                    if baseline_complete:
                        posting_key = item["postingKey"]
                        pending = dict(pending_discovery_item(SOURCE_ID, posting_key),
                                       itemType="PendingDiscovery", postingKey=posting_key, createdAt=now)
                        actions.append({"Put": {"TableName": self.table, "Item": encode(pending),
                                                "ConditionExpression": "attribute_not_exists(PK)"}})
            self.client.transact_write_items(TransactItems=actions, ClientRequestToken=uuid.uuid4().hex)

    def run(self, feed, *, max_pages=10, remaining_ms=lambda: 120000):
        state = self.claim()
        if state is None:
            return {"status": "busy_or_cooldown", "pages": 0}
        pages = 0
        try:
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
                self.persist_page(jobs, baseline)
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
                    return {"status": "complete", "pages": pages, "baselineComplete": True}
            return {"status": "checkpointed", "pages": pages, "baselineComplete": baseline}
        finally:
            self.release()
