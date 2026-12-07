"""JDM-T08: Validate stored render payloads and deliver them safely to the render queue."""
import hashlib
import json
import time

from botocore.exceptions import ClientError

from froop_keys import match, user_pk, work

_USER_PREFIX = user_pk("u")[:-1]
_WORK_PREFIX = work("u", "w")["SK"][:-1]
from jobicy_postings import _decode, _encode, _whole_int
from match_creator import create_match

MAX_RENDER_PAYLOAD_BYTES = 200 * 1024
_REQUIRED_KEYS = frozenset({
    "schemaVersion",
    "sub",
    "postingKey",
    "docId",
    "requestId",
    "generation",
    "reason",
    "rankedExperiences",
    "rankedProjects",
    "skills",
})
_ALLOWED_KEYS = _REQUIRED_KEYS | {"rankedSectionBullets"}
_VALID_REASONS = frozenset({"new_match", "regenerate"})


class InvalidRenderPayload(ValueError):
    def __init__(self, error_code, message):
        super().__init__(message)
        self.error_code = error_code


class RenderPayloadTooLarge(InvalidRenderPayload):
    pass


def _primary_key(key_dict):
    return {"PK": key_dict["PK"], "SK": key_dict["SK"]}


def _get_item(db, table, key_dict):
    raw = db.get_item(TableName=table, Key=_encode(_primary_key(key_dict)), ConsistentRead=True).get("Item")
    return _decode(raw) if raw is not None else None


def _emit(log, payload):
    emit = print if log is None else log
    emit(json.dumps(payload, sort_keys=True))


def _key_hash(raw_row):
    seed = f"{raw_row.get('PK', '')}|{raw_row.get('SK', '')}".encode("utf-8", errors="replace")
    return hashlib.sha256(seed).hexdigest()[:16]


def validate_render_payload(
    raw_payload,
    *,
    sub=None,
    posting_key=None,
    doc_id=None,
    request_id=None,
    generation=None,
):
    """Validate serialized JDM-I03 JSON bytes (<= 200 KiB) without mutating or re-encoding."""
    if not isinstance(raw_payload, str) or not raw_payload:
        raise InvalidRenderPayload("invalid_render_payload", "Stored renderPayload must be a non-empty JSON string")
    byte_len = len(raw_payload.encode("utf-8"))
    if byte_len > MAX_RENDER_PAYLOAD_BYTES:
        raise RenderPayloadTooLarge(
            "render_payload_too_large",
            f"renderPayload is {byte_len} bytes, over the {MAX_RENDER_PAYLOAD_BYTES}-byte limit",
        )
    try:
        parsed = json.loads(raw_payload)
    except ValueError as exc:
        raise InvalidRenderPayload("invalid_render_payload", "Stored renderPayload is not valid JSON") from exc
    if not isinstance(parsed, dict):
        raise InvalidRenderPayload("invalid_render_payload", "renderPayload must be a JSON object")

    keys = set(parsed)
    missing = _REQUIRED_KEYS - keys
    extra = keys - _ALLOWED_KEYS
    if missing or extra:
        raise InvalidRenderPayload("invalid_render_payload", "renderPayload keys do not match JDM-I03")

    if type(parsed["schemaVersion"]) is not int or parsed["schemaVersion"] != 1:
        raise InvalidRenderPayload("invalid_render_payload", "Unsupported JDM-I03 schemaVersion")
    if parsed["reason"] not in _VALID_REASONS:
        raise InvalidRenderPayload("invalid_render_payload", "Unsupported JDM-I03 render reason")
    if type(parsed["generation"]) is not int or parsed["generation"] < 1:
        raise InvalidRenderPayload("invalid_render_payload", "renderPayload generation must be a positive integer")

    for str_field in ("sub", "postingKey", "docId", "requestId"):
        if not isinstance(parsed[str_field], str) or not parsed[str_field]:
            raise InvalidRenderPayload("invalid_render_payload", f"renderPayload {str_field} must be non-empty")
    for list_field in ("rankedExperiences", "rankedProjects", "skills"):
        if not isinstance(parsed[list_field], list):
            raise InvalidRenderPayload("invalid_render_payload", f"renderPayload {list_field} must be a list")
    if "rankedSectionBullets" in parsed and not isinstance(parsed["rankedSectionBullets"], list):
        raise InvalidRenderPayload("invalid_render_payload", "renderPayload rankedSectionBullets must be a list")

    expected = {
        "sub": sub,
        "postingKey": posting_key,
        "docId": doc_id,
        "requestId": request_id,
        "generation": generation,
    }
    for field, want in expected.items():
        if want is not None and parsed[field] != want:
            raise InvalidRenderPayload("invalid_render_payload", f"renderPayload {field} does not match Work record")
    return parsed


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
    try:
        db.update_item(
            TableName=table,
            Key=_encode(_primary_key(work(sub, work_id))),
            UpdateExpression=update,
            ConditionExpression="#state = :rp AND requestId = :rid AND generation = :gen",
            ExpressionAttributeNames={"#state": "state"},
            ExpressionAttributeValues=_encode({
                ":failed": "failed",
                ":reason": reason,
                ":rp": "render_pending",
                ":rid": req_id,
                ":gen": gen,
            }),
        )
        return True
    except ClientError as exc:
        if exc.response.get("Error", {}).get("Code") == "ConditionalCheckFailedException":
            return False
        raise


def _mark_render_complete(db, table, sub, work_id, posting_key, *, request_id, generation, sent_at):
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
    )


def handoff_and_send(db, table, sqs, render_queue_url, lease, payload, doc_condition, *, clock=time.time, log=None):
    """Commit the Match (JDM-T07) and deliver stored renderPayload to SQS (JDM-T08)."""
    outcome = create_match(db, table, lease, payload, doc_condition, clock=clock)
    if outcome != "created":
        return outcome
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


def make_render_handoff(db, table, sqs, render_queue_url, *, clock=time.time, log=None):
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
