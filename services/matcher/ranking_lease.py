"""JDM-T02: claim a JDM-I02 queue reference before ranking. JDM-T09 adds the regeneration commands."""
from dataclasses import dataclass
import json
import time
from uuid import uuid4

from botocore.exceptions import ClientError

from froop_keys import JOBICY_SOURCE_ID, match, subscription, work
from froop_logging import Logger
from jobicy_postings import _decode, _encode


_LOG = Logger("matcher")


class RetryClaim(RuntimeError):
    """Leave this delivery unacknowledged so a live or contested claim can be retried."""


@dataclass(frozen=True)
class RankingLease:
    sub: str
    work_id: str
    posting_key: str
    request_id: str
    generation: int
    owner: str
    lease_generation: int
    work_type: str = "new_match"
    target_doc_id: str | None = None  # a fan-out child ranks only against its upload's bank (JDM-I05)

    def write_guard(self, table, *, clock=time.time):
        """Attach this condition to the work update in the ranking result transaction."""
        return {
            "TableName": table, "Key": _encode(work(self.sub, self.work_id)),
            "ConditionExpression": ("#state = :ranking AND leaseUntil > :now AND leaseOwner = :owner "
                                    "AND leaseGeneration = :fence AND generation = :generation AND requestId = :id"),
            "ExpressionAttributeNames": {"#state": "state"},
            "ExpressionAttributeValues": _encode({":ranking": "ranking", ":now": int(clock()),
                                                  ":owner": self.owner, ":fence": self.lease_generation,
                                                  ":generation": self.generation, ":id": self.request_id}),
        }


def claim_match_message(client, table, body, *, lease_seconds, max_attempts, clock=time.time, on_upload=None):
    """Return a ranking lease only after commit. None means no ranking is needed.

    RetryClaim and operational errors must fail this SQS record. A successful
    claim is not an acknowledgement: the caller still has to persist its outcome.
    An upload regeneration command is handed to `on_upload(sub, row)` (JDM-T09), which
    advances it itself; without one, the command stays pending for recovery.
    """
    if any(type(v) is not int or v <= 0 for v in (lease_seconds, max_attempts)):
        raise ValueError("lease_seconds and max_attempts must be positive integers")
    message = json.loads(body)
    if (not isinstance(message, dict) or set(message) != {"schemaVersion", "sub", "workId"}
            or type(message["schemaVersion"]) is not int or message["schemaVersion"] != 1):
        raise ValueError("Invalid JDM-I02 match reference")
    sub, work_id = message["sub"], message["workId"]
    key = _encode(work(sub, work_id))
    raw = client.get_item(TableName=table, Key=key, ConsistentRead=True).get("Item")
    if raw is None:
        return None
    row = _decode(raw)
    kind = row.get("workType")
    if row.get("itemType") == "Work" and kind in ("upload_regenerate", "per_match_regenerate"):
        # JDM-I05 commands stay durable for DB-AP16 until JDM-T08/T09 process them.
        if kind == "upload_regenerate":
            valid = row.get("targetDocId") and work_id == "regen-upload:" + row["targetDocId"]
        else:
            valid = (row.get("requestId") and row.get("postingKey")
                     and work_id == f"regen:{row['requestId']}:{row['postingKey']}")
        if not valid:
            raise ValueError("Invalid regeneration work reference")
        if kind == "upload_regenerate":
            if on_upload is not None:
                on_upload(sub, row)
            return None
        return _claim_regeneration(client, table, key, row, sub, work_id, lease_seconds=lease_seconds,
                                   max_attempts=max_attempts, clock=clock)
    if (row["itemType"] != "Work" or row.get("workType") != "new_match"
            or row["sourceId"] != JOBICY_SOURCE_ID or row["workId"] != work_id
            or work_id != "new:" + row["postingKey"]):
        raise ValueError("Work record does not match the new-match reference")
    if row["state"] not in ("pending", "ranking"):
        return None
    now = int(clock())
    if row.get("leaseUntil", 0) > now:
        raise RetryClaim("Ranking lease is active")

    member = subscription(sub, JOBICY_SOURCE_ID)
    member_key = _encode({k: member[k] for k in ("PK", "SK")})
    membership = client.get_item(TableName=table, Key=member_key, ConsistentRead=True).get("Item")
    expired_attempts = row["attemptCount"] >= max_attempts
    guard = {"TableName": table, "Key": member_key}
    if membership:
        guard.update(ConditionExpression="itemType = :kind AND sourceId = :source",
                     ExpressionAttributeValues=_encode({":kind": "Subscription", ":source": JOBICY_SOURCE_ID}))
    else:
        guard["ConditionExpression"] = "attribute_not_exists(PK)"

    fence = int(row["leaseGeneration"])
    values = {":oldState": row["state"], ":generation": row["generation"], ":fence": fence,
              ":id": row["requestId"], ":now": now}
    update = {"TableName": table, "Key": key, "ExpressionAttributeNames": {"#state": "state"},
              "ConditionExpression": ("#state = :oldState AND generation = :generation AND requestId = :id "
                                      "AND leaseGeneration = :fence AND "
                                      "(attribute_not_exists(leaseUntil) OR leaseUntil <= :now)")}
    lease = None
    if not membership or expired_attempts:
        values.update({":failed": "failed", ":error": "unsubscribed" if not membership else "attempts_exhausted"})
        update["UpdateExpression"] = "SET #state = :failed, errorCode = :error REMOVE leaseOwner, leaseUntil"
    else:
        owner = uuid4().hex
        lease = RankingLease(sub, work_id, row["postingKey"], row["requestId"], int(row["generation"]), owner, fence + 1)
        values.update({":ranking": "ranking", ":owner": owner, ":until": now + lease_seconds, ":one": 1})
        update["UpdateExpression"] = ("SET #state = :ranking, leaseOwner = :owner, leaseUntil = :until "
                                      "ADD leaseGeneration :one, attemptCount :one")
    update["ExpressionAttributeValues"] = _encode(values)
    try:
        client.transact_write_items(TransactItems=[{"ConditionCheck": guard}, {"Update": update}])
    except ClientError as exc:
        reasons = [r.get("Code") for r in exc.response.get("CancellationReasons", [])]
        if (exc.response["Error"]["Code"] == "TransactionCanceledException"
                and "ConditionalCheckFailed" in reasons
                and all(r in ("None", "ConditionalCheckFailed") for r in reasons)):
            raise RetryClaim("Work or membership changed during claim") from exc
        raise
    if lease and int(clock()) >= now + lease_seconds:
        raise RetryClaim("Lease expired during acquisition")
    return lease

def _claim_regeneration(client, table, key, row, sub, work_id, *, lease_seconds, max_attempts, clock):
    """JDM-T09: lease a per-match regeneration. Ownership is the match itself holding this request
    (DB-AP21 admitted it under the student's own partition); no subscription or live posting is
    needed, because the retained posting snapshot is ranked (JDM-007)."""
    if row["state"] not in ("pending", "ranking"):
        return None
    now = int(clock())
    if row.get("leaseUntil", 0) > now:
        raise RetryClaim("Ranking lease is active")
    request_id, generation, posting_key = row["requestId"], int(row["generation"]), row["postingKey"]
    match_key = _encode(match(sub, posting_key))
    held = client.get_item(TableName=table, Key=match_key, ConsistentRead=True).get("Item")
    held = _decode(held) if held else {}
    holds = (held.get("activeRegenerationRequestId") == request_id
             and held.get("activeRegenerationGeneration") == generation)
    fence = int(row["leaseGeneration"])
    values = {":oldState": row["state"], ":generation": generation, ":fence": fence, ":id": request_id, ":now": now}
    update = {"TableName": table, "Key": key, "ExpressionAttributeNames": {"#state": "state"},
              "ConditionExpression": ("#state = :oldState AND generation = :generation AND requestId = :id "
                                      "AND leaseGeneration = :fence AND "
                                      "(attribute_not_exists(leaseUntil) OR leaseUntil <= :now)")}
    lease = None
    items = []
    if not holds or row["attemptCount"] >= max_attempts:
        values.update({":failed": "failed", ":error": "regeneration_released" if not holds else "attempts_exhausted"})
        update["UpdateExpression"] = "SET #state = :failed, errorCode = :error REMOVE leaseOwner, leaseUntil"
        if holds:  # a final state releases the match (DB-I04 amendment A)
            items.append({"Update": {
                "TableName": table, "Key": match_key,
                "UpdateExpression": "REMOVE activeRegenerationRequestId, activeRegenerationGeneration",
                "ConditionExpression": "activeRegenerationRequestId = :rid AND activeRegenerationGeneration = :gen",
                "ExpressionAttributeValues": _encode({":rid": request_id, ":gen": generation})}})
    else:
        owner = uuid4().hex
        lease = RankingLease(sub, work_id, posting_key, request_id, generation, owner, fence + 1,
                             work_type="per_match_regenerate", target_doc_id=row.get("targetDocId"))
        values.update({":ranking": "ranking", ":owner": owner, ":until": now + lease_seconds, ":one": 1})
        update["UpdateExpression"] = ("SET #state = :ranking, leaseOwner = :owner, leaseUntil = :until "
                                      "ADD leaseGeneration :one, attemptCount :one")
        items.append({"ConditionCheck": {
            "TableName": table, "Key": match_key,
            "ConditionExpression": "activeRegenerationRequestId = :rid AND activeRegenerationGeneration = :gen",
            "ExpressionAttributeValues": _encode({":rid": request_id, ":gen": generation})}})
    update["ExpressionAttributeValues"] = _encode(values)
    try:
        client.transact_write_items(TransactItems=[*items, {"Update": update}])
    except ClientError as exc:
        if exc.response["Error"]["Code"] == "TransactionCanceledException":
            raise RetryClaim("Work or match changed during claim") from exc
        raise
    if lease and int(clock()) >= now + lease_seconds:
        raise RetryClaim("Lease expired during acquisition")
    return lease


def process_match_batch(client, table, event, rank, *, lease_seconds, max_attempts, clock=time.time,
                        on_upload=None):
    """Run an injected ranker per acquired lease and report SQS partial batch failures.

    rank(lease) must return only after committing its outcome under write_guard.
    The ranking implementation owns budget reservation and result persistence.
    """
    failures = []
    for record in event["Records"]:
        try:
            lease = claim_match_message(client, table, record["body"], lease_seconds=lease_seconds,
                                        max_attempts=max_attempts, clock=clock, on_upload=on_upload)
            if lease is not None:
                rank(lease)
                # Never acknowledge the last delivery on an in-memory result alone.
                current = client.get_item(TableName=table, Key=_encode(work(lease.sub, lease.work_id)),
                                          ConsistentRead=True, ProjectionExpression="#s",
                                          ExpressionAttributeNames={"#s": "state"}).get("Item", {})
                if current.get("state", {}).get("S") in (None, "pending", "ranking"):
                    raise RetryClaim("Ranking outcome has not been persisted")
        except Exception as exc:
            fields = {"messageId": record["messageId"]}
            if isinstance(exc, ClientError):
                fields["awsErrorCode"] = exc.response.get("Error", {}).get("Code", "Unknown")
            # Type and file:line only: an exception message can quote bank or posting text.
            if isinstance(exc, RetryClaim):
                _LOG.warning("matcher_record_retry", exc=exc, **fields)
            else:
                _LOG.error("matcher_record_failed", exc=exc, **fields)
            failures.append({"itemIdentifier": record["messageId"]})
    return {"batchItemFailures": failures}
