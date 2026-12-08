"""JDM-T09: consume the JDM-I05 regeneration commands the API writes (DB-I04 amendment A).

Two commands reach the Matcher as JDM-I02 references:

- **Upload** (`regen-upload:{docId}`, `upload_regenerate`): wait until that exact upload is the
  student's successful current bank (EB-I03 `upload_status`), then fan out one child command per
  active, unexpired, unapplied match (JDM-007, DB-AP13), admitting each child with the DB-AP21
  transaction and saving `fanoutCursor` after every page (DB-AP22).
- **Per match** (`regen:{requestId}:{postingKey}`, `per_match_regenerate`): written by the API for
  `POST /matches/{postingKey}/regenerate`, or by the fan-out above. The ranking lease, ranker and
  render handoff run it like new-match work, with `reason=regenerate`, the retained posting snapshot
  and the generation admitted for it. It never creates a digest mark or email.

The match's `activeRegenerationRequestId` and `activeRegenerationGeneration` are released when the
command's work reaches a final state (`complete` once its render request is queued, or `failed`),
conditional on both still holding this request. A pending render handoff never releases them.
"""
import json
import time

from botocore.exceptions import ClientError

from froop_keys import check_item, match, match_regeneration_work_id, posting, user_pk, work
from froop_logging import Logger
from jobicy_postings import _decode, _encode, _whole_int
from match_creator import _is_posting_eligible
from match_dispatch import send_pending_reference
from ranking_lease import RetryClaim

UPLOAD_PARSED = frozenset({"parsed", "parsed_with_unclassified"})
UPLOAD_NOT_COMPLETED_SECONDS = 24 * 60 * 60  # JDM-011: the fallback for an upload that never finishes
DEFAULT_WAIT_SECONDS = 300  # how soon to look at a still-parsing upload again (SQS allows 0 to 900)
FANOUT_PAGE_SIZE = 25
_ADMIT_ATTEMPTS = 3
_MATCH_PREFIX = match("u", "p")["SK"].removesuffix("p")

_LOG = Logger("matcher")


# --- Release (DB-I04 amendment A "Release") -----------------------------------------------

def release_update(table, sub, posting_key, request_id, generation):
    """Remove the match's active request, only while it still holds this request's values."""
    return {"Update": {
        "TableName": table, "Key": _encode(match(sub, posting_key)),
        "UpdateExpression": "REMOVE activeRegenerationRequestId, activeRegenerationGeneration",
        "ConditionExpression": "activeRegenerationRequestId = :rid AND activeRegenerationGeneration = :gen",
        "ExpressionAttributeValues": _encode({":rid": request_id, ":gen": generation}),
    }}


def write_and_release(db, table, work_update, *, sub, posting_key, request_id, generation):
    """Commit a final work write and the release together. If the match no longer holds this
    request (already released, or never admitted), commit the work write alone."""
    release = release_update(table, sub, posting_key, request_id, generation)
    try:
        db.transact_write_items(TransactItems=[{"Update": work_update}, release])
        return True
    except ClientError as exc:
        if exc.response.get("Error", {}).get("Code") != "TransactionCanceledException":
            raise
        codes = [r.get("Code") for r in exc.response.get("CancellationReasons") or []]
        if len(codes) == 2 and codes[0] in ("None", None) and codes[1] == "ConditionalCheckFailed":
            db.update_item(**work_update)
            return False
        raise


def holds_request(match_row, request_id, generation):
    return (bool(match_row) and match_row.get("activeRegenerationRequestId") == request_id
            and _whole_int(match_row.get("activeRegenerationGeneration")) == generation)


def holds_request_check(table, sub, posting_key, request_id, generation):
    """A ConditionCheck that the match still holds this regeneration at its admitted generation."""
    return {"ConditionCheck": {
        "TableName": table, "Key": _encode(match(sub, posting_key)),
        "ConditionExpression": ("activeRegenerationRequestId = :rid AND activeRegenerationGeneration = :gen "
                                "AND generation = :gen"),
        "ExpressionAttributeValues": _encode({":rid": request_id, ":gen": generation}),
    }}


# --- Render handoff for a regeneration (JDM-T08 path, reason=regenerate) -------------------

def commit_regeneration_render(db, table, lease, payload, doc_condition, *, clock=time.time):
    """Move ranked regeneration work to render_pending under its lease. The Match already exists,
    so nothing is created: no digest mark, no email field (JDM-007, DEL-008)."""
    if payload.get("reason") != "regenerate" or (
            payload.get("sub"), payload.get("postingKey"), payload.get("requestId"), payload.get("generation")) != (
            lease.sub, lease.posting_key, lease.request_id, lease.generation):
        raise ValueError("Render payload identity does not match the regeneration lease")
    guard = lease.write_guard(table, clock=clock)
    guard["ExpressionAttributeValues"][":rp"] = {"S": "render_pending"}
    work_update = dict(guard, UpdateExpression="SET #state = :rp REMOVE leaseOwner, leaseUntil, errorCode")
    items = [{"ConditionCheck": doc_condition},
             holds_request_check(table, lease.sub, lease.posting_key, lease.request_id, lease.generation),
             {"Update": work_update}]
    try:
        db.transact_write_items(TransactItems=items)
        return "render_pending"
    except ClientError as exc:
        if exc.response.get("Error", {}).get("Code") != "TransactionCanceledException":
            raise
        codes = [r.get("Code") for r in exc.response.get("CancellationReasons") or []]
    if len(codes) != 3 or codes[2] == "ConditionalCheckFailed":
        raise RetryClaim("lease_lost")
    fail = lease.write_guard(table, clock=clock)
    if codes[1] == "ConditionalCheckFailed":
        # The match no longer holds this request: nothing to release, the command just ends.
        fail.update(UpdateExpression=("SET #state = :failed, errorCode = :code "
                                      "REMOVE leaseOwner, leaseUntil, renderPayload"))
        fail["ExpressionAttributeValues"].update(_encode({":failed": "failed", ":code": "regeneration_released"}))
        db.update_item(**fail)
        return "regeneration_released"
    # The bank changed after ranking: rank again against the current bank (like new-match work).
    fail.update(UpdateExpression=("SET #state = :pending, errorCode = :code REMOVE leaseOwner, leaseUntil, "
                                  "renderPayload, docId, rankingVersion, matchQueueSentAt ADD attemptCount :undo"))
    fail["ExpressionAttributeValues"].update(_encode({":pending": "pending", ":code": "bank_changed", ":undo": -1}))
    db.update_item(**fail)
    return "bank_changed"


# --- Upload command fan-out ---------------------------------------------------------------

def _finish_upload(db, table, sub, row, state, code=None):
    expr = "SET #s = :final" + (", errorCode = :code" if code else "") + " REMOVE leaseOwner, leaseUntil"
    values = {":final": state, ":pending": "pending"}
    if code:
        values[":code"] = code
    try:
        db.update_item(TableName=table, Key=_encode(work(sub, row["workId"])), UpdateExpression=expr,
                       ConditionExpression="#s = :pending", ExpressionAttributeNames={"#s": "state"},
                       ExpressionAttributeValues=_encode(values))
    except ClientError as exc:
        if exc.response["Error"]["Code"] != "ConditionalCheckFailedException":
            raise
    _LOG.info("regeneration_upload_finished", sub=sub, state=state, errorCode=code)
    return code or state


def _wait_for_upload(db, table, sqs, queue_url, sub, row, *, delay, clock):
    """Look again later. The marker is cleared first, so if the delayed send fails the recovery
    scan (DB-AP16) still finds the command; after the send it is stamped as sent again."""
    key = _encode(work(sub, row["workId"]))
    try:
        db.update_item(TableName=table, Key=key, UpdateExpression="REMOVE matchQueueSentAt",
                       ConditionExpression="#s = :pending", ExpressionAttributeNames={"#s": "state"},
                       ExpressionAttributeValues=_encode({":pending": "pending"}))
    except ClientError as exc:
        if exc.response["Error"]["Code"] == "ConditionalCheckFailedException":
            return "finished_elsewhere"
        raise
    send_pending_reference(db, table, sqs, queue_url, sub, row["workId"], clock=clock, delay_seconds=delay)
    return "waiting_upload"


def _admit_child(db, table, sub, parent, match_row, *, now):
    """DB-AP21 for one fan-out child: the child work and the match's claim, in one transaction.
    Returns the child work ID when the child exists afterwards, else None (the match was busy,
    applied, or gone)."""
    posting_key = match_row["postingKey"]
    parent_id = parent["workId"]
    child_id = match_regeneration_work_id(parent_id, posting_key)
    for _ in range(_ADMIT_ATTEMPTS):
        if match_row is None or match_row.get("appliedAt") is not None:
            return None
        if match_row.get("activeRegenerationRequestId"):
            return child_id if match_row["activeRegenerationRequestId"] == parent_id else None
        old = _whole_int(match_row.get("generation"))
        generation = (old if old is not None else 1) + 1  # every match is created at generation 1
        child = check_item(dict(
            work(sub, child_id), itemType="Work", workType="per_match_regenerate", workId=child_id,
            requestId=parent_id, parentRequestId=parent_id, targetDocId=parent["targetDocId"],
            postingKey=posting_key, generation=generation, reason="regenerate", state="pending",
            requestedAt=now, createdAt=now, attemptCount=0, leaseGeneration=0))
        values = {":rid": parent_id, ":gen": generation}
        if old is None:
            gen_check = "attribute_not_exists(generation)"
        else:
            gen_check = "generation = :old"
            values[":old"] = old
        claim = {
            "TableName": table, "Key": _encode(match(sub, posting_key)),
            "UpdateExpression": ("SET activeRegenerationRequestId = :rid, generation = :gen, "
                                 "activeRegenerationGeneration = :gen"),
            # Children are admitted even while a render is pending (DB-I04 amendment A): that older
            # render was built from the replaced bank and loses to the raised generation (DEL-017).
            "ConditionExpression": ("attribute_exists(PK) AND attribute_not_exists(activeRegenerationRequestId) "
                                    f"AND attribute_not_exists(appliedAt) AND {gen_check}"),
            "ExpressionAttributeValues": _encode(values),
        }
        parent_check = {
            "TableName": table, "Key": _encode(work(sub, parent_id)), "ConditionExpression": "#s = :pending",
            "ExpressionAttributeNames": {"#s": "state"}, "ExpressionAttributeValues": _encode({":pending": "pending"}),
        }
        try:
            db.transact_write_items(TransactItems=[
                {"ConditionCheck": parent_check},
                {"Put": {"TableName": table, "Item": _encode(child), "ConditionExpression": "attribute_not_exists(SK)"}},
                {"Update": claim},
            ])
            return child_id
        except ClientError as exc:
            if exc.response.get("Error", {}).get("Code") != "TransactionCanceledException":
                raise
            codes = [r.get("Code") for r in exc.response.get("CancellationReasons") or []]
            if codes and codes[0] == "ConditionalCheckFailed":
                raise RetryClaim("upload command finished elsewhere") from None
            if len(codes) > 1 and codes[1] == "ConditionalCheckFailed":
                return child_id  # a repeated page: this child was already admitted
        raw = db.get_item(TableName=table, Key=_encode(match(sub, posting_key)), ConsistentRead=True).get("Item")
        match_row = _decode(raw) if raw else None
    raise RetryClaim("match changed during regeneration admission")


def _eligible(db, table, match_row, *, now):
    """JDM-007 and DB-AP13: owned, unapplied, and its posting still exists, active and unexpired."""
    if match_row.get("itemType") != "Match" or match_row.get("appliedAt") is not None:
        return False
    posting_key = match_row.get("postingKey")
    if not isinstance(posting_key, str) or not posting_key:
        return False
    raw = db.get_item(TableName=table, Key=_encode(posting(posting_key)), ConsistentRead=True).get("Item")
    return _is_posting_eligible(_decode(raw) if raw else None, now_epoch=now)


def _fan_out(db, table, sqs, queue_url, sub, row, *, page_size, clock):
    cursor = row.get("fanoutCursor")
    admitted = 0
    while True:
        query = {"TableName": table, "KeyConditionExpression": "PK = :pk AND begins_with(SK, :match)",
                 "ExpressionAttributeValues": _encode({":pk": user_pk(sub), ":match": _MATCH_PREFIX}),
                 "ConsistentRead": True, "Limit": page_size}
        if cursor:
            query["ExclusiveStartKey"] = _encode(cursor)
        page = db.query(**query)
        now = int(clock())
        children = []
        for raw in page.get("Items", []):
            match_row = _decode(raw)
            if not _eligible(db, table, match_row, now=now):
                continue
            child_id = _admit_child(db, table, sub, row, match_row, now=now)
            if child_id:
                children.append(child_id)
        next_cursor = _decode(page["LastEvaluatedKey"]) if page.get("LastEvaluatedKey") else None
        _save_cursor(db, table, sub, row["workId"], old=cursor, new=next_cursor)
        for child_id in children:
            # Best effort: a child the send misses stays pending without a marker for recovery.
            try:
                send_pending_reference(db, table, sqs, queue_url, sub, child_id, clock=clock)
            except Exception as exc:  # noqa: BLE001 - DB-AP16 recovery sends it
                _LOG.warning("regeneration_child_send_failed", sub=sub, exc=exc)
        admitted += len(children)
        if next_cursor is None:
            return admitted
        cursor = next_cursor


def _save_cursor(db, table, sub, work_id, *, old, new):
    """DB-AP22: record the page as done before moving on, fenced on the page this worker read."""
    names = {"#s": "state"}
    values = {":pending": "pending"}
    condition = "#s = :pending AND "
    if old is None:
        condition += "attribute_not_exists(fanoutCursor)"
    else:
        condition += "fanoutCursor = :old"
        values[":old"] = old
    if new is None:
        expr = "SET #s = :complete REMOVE fanoutCursor, leaseOwner, leaseUntil"
        values[":complete"] = "complete"
    else:
        expr = "SET fanoutCursor = :new"
        values[":new"] = new
    try:
        db.update_item(TableName=table, Key=_encode(work(sub, work_id)), UpdateExpression=expr,
                       ConditionExpression=condition, ExpressionAttributeNames=names,
                       ExpressionAttributeValues=_encode(values))
    except ClientError as exc:
        if exc.response["Error"]["Code"] == "ConditionalCheckFailedException":
            raise RetryClaim("another worker advanced this fan-out") from None
        raise


def process_upload_command(db, table, bank, sqs, queue_url, sub, row, *, clock=time.time,
                           page_size=FANOUT_PAGE_SIZE, wait_seconds=DEFAULT_WAIT_SECONDS):
    """Advance one upload_regenerate command as far as it can go now. Safe to run twice."""
    if row.get("state") != "pending":
        return "not_pending"
    doc_id = row["targetDocId"]
    status = bank.upload_status(sub, doc_id)
    kind = status.get("status")
    if kind in UPLOAD_PARSED:
        if not status.get("isCurrentBank"):
            return _finish_upload(db, table, sub, row, "failed", "upload_superseded")
        admitted = _fan_out(db, table, sqs, queue_url, sub, row, page_size=page_size, clock=clock)
        _LOG.info("regeneration_upload_fanned_out", sub=sub, children=admitted)
        return "complete"
    if kind == "failed":
        return _finish_upload(db, table, sub, row, "failed", "upload_failed")
    if kind == "expired":
        return _finish_upload(db, table, sub, row, "failed", "upload_expired")
    requested = _whole_int(row.get("requestedAt"))
    if requested is None or int(clock()) - requested >= UPLOAD_NOT_COMPLETED_SECONDS:
        return _finish_upload(db, table, sub, row, "failed", "upload_not_completed")
    return _wait_for_upload(db, table, sqs, queue_url, sub, row, delay=wait_seconds, clock=clock)


def make_upload_processor(db, table, bank, sqs, queue_url, *, clock=time.time, wait_seconds=DEFAULT_WAIT_SECONDS):
    """The `on_upload(sub, row)` callback the match-queue batch hands upload commands to."""
    def on_upload(sub, row):
        return process_upload_command(db, table, bank, sqs, queue_url, sub, row, clock=clock,
                                      wait_seconds=wait_seconds)
    return on_upload


def reference(sub, work_id):
    return json.dumps({"schemaVersion": 1, "sub": sub, "workId": work_id})
