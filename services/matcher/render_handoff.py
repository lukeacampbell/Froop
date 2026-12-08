"""JDM-T08: Validate stored render payloads and deliver them safely to the render queue."""
import hashlib
import json
import time

from botocore.exceptions import ClientError

from contracts.jdm_i03 import MAX_RENDER_PAYLOAD_BYTES, InvalidRenderPayload, RenderPayloadTooLarge, validate_render_payload
from froop_keys import match, user_pk, work
from froop_logging import Logger

_USER_PREFIX = user_pk("u")[:-1]
_WORK_PREFIX = work("u", "w")["SK"][:-1]
from jobicy_postings import _decode, _encode, _whole_int
from match_creator import create_match
from regeneration import commit_regeneration_render, release_update, write_and_release

def _primary_key(key_dict):
    return {"PK": key_dict["PK"], "SK": key_dict["SK"]}


def _get_item(db, table, key_dict):
    raw = db.get_item(TableName=table, Key=_encode(_primary_key(key_dict)), ConsistentRead=True).get("Item")
    return _decode(raw) if raw is not None else None


def _emit(log, payload):
    """One froop_logging line (OPS-I04); `log` is an optional sink for the finished JSON string."""
    fields = dict(payload)
    message = fields.pop("event")
    Logger("matcher", out=log).warning(message, **fields)


def _key_hash(raw_row):
    seed = f"{raw_row.get('PK', '')}|{raw_row.get('SK', '')}".encode("utf-8", errors="replace")
    return hashlib.sha256(seed).hexdigest()[:16]





def _matches_active_generation(match_row, work_row):
    work_gen = _whole_int(work_row.get("generation"))
    match_gen = _whole_int(match_row.get("generation"))
    if work_gen is None or match_gen is None or match_gen != work_gen:
        return False
    reason = work_row.get("reason")
    if reason == "new_match":
        return match_row.get("requestId") == work_row.get("requestId")
    if reason == "regenerate":
        return (
            match_row.get("activeRegenerationRequestId") == work_row.get("requestId")
            and _whole_int(match_row.get("activeRegenerationGeneration")) == work_gen
        )
    return False


def _mark_render_failed(db, table, sub, work_id, work_row, *, reason, remove_payload=False):
    gen = _whole_int(work_row.get("generation"))
    req_id = work_row.get("requestId")
    if gen is None or not isinstance(req_id, str) or not req_id:
        return False
    update = "SET #state = :failed, errorCode = :reason REMOVE leaseOwner, leaseUntil"
    if remove_payload:
        update += ", renderPayload"
    work_update = {
        "TableName": table,
        "Key": _encode(_primary_key(work(sub, work_id))),
        "UpdateExpression": update,
        "ConditionExpression": "#state = :rp AND requestId = :rid AND generation = :gen",
        "ExpressionAttributeNames": {"#state": "state"},
        "ExpressionAttributeValues": _encode({
            ":failed": "failed",
            ":reason": reason,
            ":rp": "render_pending",
            ":rid": req_id,
            ":gen": gen,
        }),
    }
    try:
        if work_row.get("reason") == "regenerate":
            # JDM-T09: a final state releases the match while it still holds this request.
            write_and_release(db, table, work_update, sub=sub, posting_key=work_row.get("postingKey"),
                              request_id=req_id, generation=gen)
        else:
            db.update_item(**work_update)
        return True
    except ClientError as exc:
        if exc.response.get("Error", {}).get("Code") in ("ConditionalCheckFailedException",
                                                          "TransactionCanceledException"):
            return False
        raise


def _mark_render_complete(db, table, sub, work_id, posting_key, *, request_id, generation, sent_at,
                          regenerate=False):
    if regenerate:
        # JDM-T09: the render request is queued, so the command is final: release the match,
        # conditional on the match still holding this request at this generation.
        match_check = release_update(table, sub, posting_key, request_id, generation)
        match_check["Update"]["ConditionExpression"] += " AND generation = :gen"
    else:
        match_check = {
            "ConditionCheck": {
                "TableName": table,
                "Key": _encode(_primary_key(match(sub, posting_key))),
                "ConditionExpression": "attribute_exists(PK) AND generation = :gen",
                "ExpressionAttributeValues": _encode({":gen": generation}),
            }
        }
    work_update = {
        "Update": {
            "TableName": table,
            "Key": _encode(_primary_key(work(sub, work_id))),
            "UpdateExpression": "SET #state = :complete, renderQueueSentAt = :sent REMOVE leaseOwner, leaseUntil",
            "ConditionExpression": "#state = :rp AND requestId = :rid AND generation = :gen",
            "ExpressionAttributeNames": {"#state": "state"},
            "ExpressionAttributeValues": _encode({
                ":complete": "complete",
                ":sent": sent_at,
                ":rp": "render_pending",
                ":rid": request_id,
                ":gen": generation,
            }),
        }
    }
    try:
        db.transact_write_items(TransactItems=[match_check, work_update])
        return "sent"
    except ClientError as exc:
        if exc.response.get("Error", {}).get("Code") != "TransactionCanceledException":
            raise
        reasons = exc.response.get("CancellationReasons") or []
        fresh_work = _get_item(db, table, work(sub, work_id))
        if (
            fresh_work
            and fresh_work.get("state") == "complete"
            and fresh_work.get("requestId") == request_id
            and _whole_int(fresh_work.get("generation")) == generation
        ):
            return "already_complete"
        if len(reasons) == 2 and reasons[0].get("Code") == "ConditionalCheckFailed":
            if fresh_work and fresh_work.get("state") == "render_pending":
                _mark_render_failed(db, table, sub, work_id, fresh_work, reason="stale_generation")
            return "stale_generation"
        fresh_match = _get_item(db, table, match(sub, posting_key))
        if fresh_work and fresh_work.get("state") == "render_pending" and (
            fresh_match is None or not _matches_active_generation(fresh_match, fresh_work)
        ):
            _mark_render_failed(db, table, sub, work_id, fresh_work, reason="stale_generation")
            return "stale_generation"
        return "conflict"


def send_render_payload(db, table, sqs, render_queue_url, sub, work_id, *, clock=time.time, log=None):
    """Send stored renderPayload for a render_pending Work item to SQS and finalize Work."""
    work_row = _get_item(db, table, work(sub, work_id))
    if work_row is None:
        return "missing"
    state = work_row.get("state")
    if state == "complete":
        return "already_complete"
    if state != "render_pending":
        return "not_render_pending"

    posting_key = work_row.get("postingKey")
    doc_id = work_row.get("docId")
    request_id = work_row.get("requestId")
    work_gen = _whole_int(work_row.get("generation"))
    raw_payload = work_row.get("renderPayload")

    try:
        validate_render_payload(
            raw_payload,
            sub=sub,
            posting_key=posting_key,
            doc_id=doc_id,
            request_id=request_id,
            generation=work_gen,
        )
    except InvalidRenderPayload as exc:
        _mark_render_failed(
            db,
            table,
            sub,
            work_id,
            work_row,
            reason=exc.error_code,
            remove_payload=isinstance(exc, RenderPayloadTooLarge),
        )
        _emit(log, {"event": "matcher_render_payload_invalid", "errorCode": exc.error_code})
        return exc.error_code

    match_row = _get_item(db, table, match(sub, posting_key))
    if match_row is None:
        _mark_render_failed(db, table, sub, work_id, work_row, reason="missing_match")
        return "missing_match"
    if not _matches_active_generation(match_row, work_row):
        _mark_render_failed(db, table, sub, work_id, work_row, reason="stale_generation")
        return "stale_generation"

    sqs.send_message(QueueUrl=render_queue_url, MessageBody=raw_payload)
    return _mark_render_complete(
        db,
        table,
        sub,
        work_id,
        posting_key,
        request_id=request_id,
        generation=work_gen,
        sent_at=int(clock()),
        regenerate=work_row.get("reason") == "regenerate",
    )


def handoff_and_send(db, table, sqs, render_queue_url, lease, payload, doc_condition, *, clock=time.time, log=None,
                     on_created=None):
    """Commit the Match (JDM-T07) and deliver stored renderPayload to SQS (JDM-T08).
    A regeneration's Match already exists: its work moves to render_pending instead (JDM-T09)."""
    if isinstance(payload, dict) and payload.get("reason") == "regenerate":
        outcome = commit_regeneration_render(db, table, lease, payload, doc_condition, clock=clock)
        if outcome != "render_pending":
            return outcome
    else:
        outcome = create_match(db, table, lease, payload, doc_condition, clock=clock)
        if outcome != "created":
            return outcome
        if on_created is not None:
            on_created()  # JDM-T10 criterion 3: the handler counts new matches for the Matches metric
    return send_render_payload(
        db,
        table,
        sqs,
        render_queue_url,
        lease.sub,
        lease.work_id,
        clock=clock,
        log=log,
    )


def make_render_handoff(db, table, sqs, render_queue_url, *, clock=time.time, log=None, on_created=None):
    """Return a JDM-T06 process_ranking_batch handoff callback committing Matches and queuing renders."""
    def handoff(lease, payload, doc_condition):
        return handoff_and_send(
            db,
            table,
            sqs,
            render_queue_url,
            lease,
            payload,
            doc_condition,
            clock=clock,
            log=log,
            on_created=on_created,
        )

    return handoff


def _work_identity(row):
    pk = row.get("PK")
    sk = row.get("SK")
    work_id = row.get("workId")
    if (
        not isinstance(pk, str)
        or not pk.startswith(_USER_PREFIX)
        or not isinstance(sk, str)
        or not sk.startswith(_WORK_PREFIX)
    ):
        raise ValueError("Invalid Work primary key")
    sub = pk[len(_USER_PREFIX):]
    resolved_id = sk[len(_WORK_PREFIX):]
    if work_id is not None and work_id != resolved_id:
        raise ValueError("Work workId mismatch")
    expected = work(sub, resolved_id)
    if expected["PK"] != pk or expected["SK"] != sk:
        raise ValueError("Work key validation failed")
    return sub, resolved_id


def recover_render_pending_items(db, table, sqs, render_queue_url, items, *, clock=time.time, log=None):
    """Send stored renderPayloads for render_pending Work rows found in one scan page."""
    counts = {"sent": 0, "skipped": 0, "failed": 0}
    for row in items:
        if not isinstance(row, dict) or row.get("itemType") != "Work" or row.get("state") != "render_pending":
            continue
        try:
            sub, work_id = _work_identity(row)
        except ValueError:
            _emit(log, {"event": "matcher_render_recovery_invalid_row", "keyHash": _key_hash(row)})
            counts["failed"] += 1
            continue
        result = send_render_payload(db, table, sqs, render_queue_url, sub, work_id, clock=clock, log=log)
        if result == "sent":
            counts["sent"] += 1
        elif result in ("invalid_render_payload", "render_payload_too_large", "missing_match", "stale_generation"):
            counts["failed"] += 1
        else:
            counts["skipped"] += 1
    return counts


def recover_render_pending_page(
    db,
    table,
    sqs,
    render_queue_url,
    *,
    cursor=None,
    page_size=100,
    clock=time.time,
    log=None,
):
    """Scan one page of render_pending Work and deliver due render payloads."""
    scan_args = {
        "TableName": table,
        "ConsistentRead": True,
        "FilterExpression": "itemType = :w AND #state = :rp",
        "ExpressionAttributeNames": {"#state": "state"},
        "ExpressionAttributeValues": _encode({":w": "Work", ":rp": "render_pending"}),
        "Limit": page_size,
    }
    if cursor is not None:
        scan_args["ExclusiveStartKey"] = cursor
    page = db.scan(**scan_args)
    items = [_decode(raw) for raw in page.get("Items", [])]
    recover_render_pending_items(db, table, sqs, render_queue_url, items, clock=clock, log=log)
    return page.get("LastEvaluatedKey")
