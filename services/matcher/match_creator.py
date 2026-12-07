"""JDM-T07: Create Match items and digest index marks atomically under the ranking lease."""
from datetime import datetime, timezone
import json
import time

from botocore.exceptions import ClientError

from froop_keys import (
    canonical_created_at,
    check_item,
    digest_mark_gsi2,
    match,
    match_feed_gsi3,
    posting,
    settings,
    subscription,
    work,
)
from jobicy_postings import _decode, _encode, _whole_int, is_jobicy_posting_eligible, matches_user_filters
from ranking_lease import RetryClaim

MAX_SNAPSHOT_BYTES = 128 * 1024
DEFAULT_RANKING_VERSION = "ranking_v1"
VALID_DELIVERY_MODES = frozenset({"instant", "hourly", "daily"})
DIGEST_MODES = frozenset({"hourly", "daily"})
_SNAPSHOT_REQUIRED_FIELDS = ("title", "company", "location", "applyUrl", "description")
_SETTINGS_GUARD_ATTRS = ("deliveryMode", "titleIncludes", "titleExcludes", "locationIncludes")


class _SnapshotError(ValueError):
    def __init__(self, error_code, message):
        super().__init__(message)
        self.error_code = error_code


def _primary_key(row):
    return {"PK": row["PK"], "SK": row["SK"]}


def _get_item(db, table, key):
    raw = db.get_item(TableName=table, Key=_encode(_primary_key(key)), ConsistentRead=True).get("Item")
    return _decode(raw) if raw is not None else None


def _utc_now(clock):
    raw_now = clock()
    now_epoch = int(raw_now)
    now_dt = datetime.fromtimestamp(float(raw_now), tz=timezone.utc)
    created_at = canonical_created_at(now_dt.strftime("%Y-%m-%dT%H:%M:%S.%fZ"))
    return now_epoch, now_dt, created_at


def _build_snapshot(post):
    snapshot = {}
    for field in _SNAPSHOT_REQUIRED_FIELDS:
        val = post.get(field)
        if not isinstance(val, str):
            raise _SnapshotError("posting_invalid", f"Posting snapshot field {field!r} must be a string")
        snapshot[field] = val
    if not snapshot["title"].strip() or not snapshot["company"].strip() or not snapshot["applyUrl"].strip():
        raise _SnapshotError("posting_invalid", "Posting snapshot title, company, and applyUrl must be non-empty")
    attribution = post.get("attribution")
    if isinstance(attribution, str) and attribution:
        snapshot["attribution"] = attribution
    elif post.get("provider") == "jobicy":
        raise _SnapshotError("posting_invalid", "Jobicy posting snapshot requires attribution")
    encoded = json.dumps(snapshot, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    if len(encoded) > MAX_SNAPSHOT_BYTES:
        raise _SnapshotError("snapshot_too_large", f"Posting snapshot is {len(encoded)} bytes, over {MAX_SNAPSHOT_BYTES}")
    return snapshot


def _is_posting_eligible(post, *, now_epoch):
    if not isinstance(post, dict) or post.get("itemType") != "Posting":
        return False
    if post.get("provider") == "jobicy":
        return is_jobicy_posting_eligible(post, now=now_epoch, has_pending=True)
    if post.get("active") is not True:
        return False
    expires_at = post.get("expiresAt")
    if expires_at is None:
        return True
    parsed_expiry = _whole_int(expires_at)
    return parsed_expiry is not None and parsed_expiry > now_epoch


def _posting_condition(table, posting_key, post, *, now_epoch):
    cond = {
        "TableName": table,
        "Key": _encode(_primary_key(posting(posting_key))),
    }
    if post.get("provider") == "jobicy":
        cond["ConditionExpression"] = "attribute_exists(PK) AND availability = :avail AND expiresAt > :now"
        cond["ExpressionAttributeValues"] = _encode({":avail": "advertised", ":now": now_epoch})
    elif post.get("expiresAt") is not None:
        cond["ConditionExpression"] = "attribute_exists(PK) AND active = :active AND expiresAt > :now"
        cond["ExpressionAttributeValues"] = _encode({":active": True, ":now": now_epoch})
    else:
        cond["ConditionExpression"] = "attribute_exists(PK) AND active = :active"
        cond["ExpressionAttributeValues"] = _encode({":active": True})
    return cond


def _settings_condition(table, sub, user_settings):
    parts = ["attribute_exists(PK)"]
    names = {}
    values = {}
    for idx, attr in enumerate(_SETTINGS_GUARD_ATTRS):
        name = f"#s{idx}"
        names[name] = attr
        if attr in user_settings:
            val_key = f":sv{idx}"
            parts.append(f"{name} = {val_key}")
            values[val_key] = user_settings[attr]
        else:
            parts.append(f"attribute_not_exists({name})")
    cond = {
        "TableName": table,
        "Key": _encode(_primary_key(settings(sub))),
        "ConditionExpression": " AND ".join(parts),
        "ExpressionAttributeNames": names,
    }
    if values:
        cond["ExpressionAttributeValues"] = _encode(values)
    return cond


def _park_work(db, table, lease, *, state, reason, clock):
    guard = lease.write_guard(table, clock=clock)
    update = {
        "TableName": guard["TableName"],
        "Key": guard["Key"],
        "ConditionExpression": guard["ConditionExpression"],
        "ExpressionAttributeNames": dict(guard["ExpressionAttributeNames"]),
        "ExpressionAttributeValues": dict(guard["ExpressionAttributeValues"]),
    }
    values = {":state": state, ":reason": reason}
    if state == "pending":
        update["UpdateExpression"] = (
            "SET #state = :state, errorCode = :reason "
            "REMOVE leaseOwner, leaseUntil, renderPayload, docId, rankingVersion, matchQueueSentAt "
            "ADD attemptCount :undo"
        )
        values[":undo"] = -1
    else:
        update["UpdateExpression"] = (
            "SET #state = :state, errorCode = :reason "
            "REMOVE leaseOwner, leaseUntil, renderPayload"
        )
    update["ExpressionAttributeValues"].update(_encode(values))
    try:
        db.update_item(**update)
    except ClientError as exc:
        if exc.response.get("Error", {}).get("Code") == "ConditionalCheckFailedException":
            raise RetryClaim("lease_lost") from None
        raise


def _validate_inputs(lease, payload, doc_condition):
    if not isinstance(payload, dict) or payload.get("schemaVersion") != 1:
        raise ValueError("Render payload must have schemaVersion 1")
    if payload.get("reason") != "new_match":
        raise ValueError(f"Match creator handles new_match payloads, got {payload.get('reason')!r}")
    if (
        payload.get("sub") != lease.sub
        or payload.get("postingKey") != lease.posting_key
        or payload.get("requestId") != lease.request_id
        or payload.get("generation") != lease.generation
    ):
        raise ValueError("Render payload identity does not match ranking lease")
    doc_id = payload.get("docId")
    if not isinstance(doc_id, str) or not doc_id:
        raise ValueError("Render payload must include a non-empty docId")
    if not isinstance(doc_condition, dict) or "ConditionExpression" not in doc_condition:
        raise ValueError("doc_condition must be an ExperienceBank ConditionCheck dict")
    return doc_id


def _verify_active_lease(work_row, lease, *, now_epoch):
    lease_until = _whole_int(work_row.get("leaseUntil")) if work_row else None
    if (
        not work_row
        or work_row.get("state") != "ranking"
        or work_row.get("leaseOwner") != lease.owner
        or _whole_int(work_row.get("leaseGeneration")) != lease.lease_generation
        or _whole_int(work_row.get("generation")) != lease.generation
        or work_row.get("requestId") != lease.request_id
        or lease_until is None
        or lease_until <= now_epoch
    ):
        raise RetryClaim("lease_lost")


def create_match(db, table, lease, payload, doc_condition, *, clock=time.time):
    """Validate snapshot/eligibility and atomically create Match + GSI2/GSI3 marks under lease."""
    doc_id = _validate_inputs(lease, payload, doc_condition)
    sub = lease.sub
    posting_key = lease.posting_key

    for _attempt in range(3):
        now_epoch, now_dt, created_at = _utc_now(clock)
        work_row = _get_item(db, table, work(sub, lease.work_id))
        _verify_active_lease(work_row, lease, now_epoch=now_epoch)

        post = _get_item(db, table, posting(posting_key))
        if not _is_posting_eligible(post, now_epoch=now_epoch):
            _park_work(db, table, lease, state="failed", reason="posting_expired", clock=clock)
            return "posting_expired"

        source_id = work_row.get("sourceId") or post.get("sourceId")
        if not isinstance(source_id, str) or not source_id:
            _park_work(db, table, lease, state="failed", reason="missing_source", clock=clock)
            return "missing_source"

        sub_row = _get_item(db, table, subscription(sub, source_id))
        if not sub_row:
            _park_work(db, table, lease, state="failed", reason="unsubscribed", clock=clock)
            return "unsubscribed"

        user_settings = _get_item(db, table, settings(sub))
        if not matches_user_filters(post, user_settings):
            _park_work(db, table, lease, state="failed", reason="filtered", clock=clock)
            return "filtered"

        if work_row.get("discoveryOrigin") == "subscription_backfill":
            delivery_mode = "daily"
        else:
            raw_mode = user_settings.get("deliveryMode")
            if raw_mode not in VALID_DELIVERY_MODES:
                _park_work(db, table, lease, state="failed", reason="invalid_settings", clock=clock)
                return "invalid_settings"
            delivery_mode = raw_mode

        try:
            snapshot = _build_snapshot(post)
        except _SnapshotError as exc:
            _park_work(db, table, lease, state="failed", reason=exc.error_code, clock=clock)
            return exc.error_code

        ranking_version = work_row.get("rankingVersion")
        if not isinstance(ranking_version, str) or not ranking_version:
            ranking_version = DEFAULT_RANKING_VERSION

        match_item = {
            **match(sub, posting_key),
            **match_feed_gsi3(sub, created_at, posting_key),
            "itemType": "Match",
            "postingKey": posting_key,
            "postingSnapshot": snapshot,
            "title": snapshot["title"],
            "company": snapshot["company"],
            "location": snapshot["location"],
            "createdAt": created_at,
            "docId": doc_id,
            "requestId": lease.request_id,
            "generation": lease.generation,
            "deliveryMode": delivery_mode,
            "rankingVersion": ranking_version,
            "renderStatus": "pending",
        }
        if delivery_mode in DIGEST_MODES:
            match_item.update(digest_mark_gsi2(delivery_mode, now_dt, sub, created_at, posting_key))

        try:
            check_item(match_item)
        except ValueError:
            _park_work(db, table, lease, state="failed", reason="match_too_large", clock=clock)
            return "match_too_large"

        guard = lease.write_guard(table, clock=clock)
        work_update = {
            "TableName": guard["TableName"],
            "Key": guard["Key"],
            "ConditionExpression": guard["ConditionExpression"],
            "ExpressionAttributeNames": dict(guard["ExpressionAttributeNames"]),
            "ExpressionAttributeValues": {
                **guard["ExpressionAttributeValues"],
                ":render_pending": _encode({":x": "render_pending"})[":x"],
            },
            "UpdateExpression": "SET #state = :render_pending REMOVE leaseOwner, leaseUntil, errorCode",
        }

        transact_items = [
            {
                "ConditionCheck": {
                    "TableName": table,
                    "Key": _encode(_primary_key(subscription(sub, source_id))),
                    "ConditionExpression": "attribute_exists(PK)",
                }
            },
            {"ConditionCheck": _posting_condition(table, posting_key, post, now_epoch=now_epoch)},
            {"ConditionCheck": _settings_condition(table, sub, user_settings)},
            {"ConditionCheck": doc_condition},
            {
                "Put": {
                    "TableName": table,
                    "Item": _encode(match_item),
                    "ConditionExpression": "attribute_not_exists(PK)",
                }
            },
            {"Update": work_update},
        ]

        try:
            db.transact_write_items(TransactItems=transact_items)
            return "created"
        except ClientError as exc:
            if exc.response.get("Error", {}).get("Code") != "TransactionCanceledException":
                raise
            reasons = exc.response.get("CancellationReasons") or []
            if len(reasons) != len(transact_items):
                # Fallback diagnosis if mock/proxy omits CancellationReasons.
                outcome = _diagnose_without_reasons(
                    db,
                    table,
                    lease,
                    source_id=source_id,
                    previous_settings=user_settings,
                    now_epoch=now_epoch,
                    clock=clock,
                )
                if outcome == "retry_settings":
                    continue
                if outcome is not None:
                    return outcome
                raise

            codes = [entry.get("Code") for entry in reasons]
            if codes[5] == "ConditionalCheckFailed":
                raise RetryClaim("lease_lost") from None
            if codes[4] == "ConditionalCheckFailed":
                _park_work(db, table, lease, state="complete", reason="match_already_exists", clock=clock)
                return "match_already_exists"
            if codes[0] == "ConditionalCheckFailed":
                _park_work(db, table, lease, state="failed", reason="unsubscribed", clock=clock)
                return "unsubscribed"
            if codes[1] == "ConditionalCheckFailed":
                _park_work(db, table, lease, state="failed", reason="posting_expired", clock=clock)
                return "posting_expired"
            if codes[2] == "ConditionalCheckFailed":
                fresh_settings = _get_item(db, table, settings(sub))
                if not matches_user_filters(post, fresh_settings):
                    _park_work(db, table, lease, state="failed", reason="filtered", clock=clock)
                    return "filtered"
                continue
            if codes[3] == "ConditionalCheckFailed":
                _park_work(db, table, lease, state="pending", reason="bank_changed", clock=clock)
                return "bank_changed"
            raise

    raise RetryClaim("settings_changed")


def _diagnose_without_reasons(db, table, lease, *, source_id, previous_settings, now_epoch, clock):
    work_row = _get_item(db, table, work(lease.sub, lease.work_id))
    _verify_active_lease(work_row, lease, now_epoch=now_epoch)
    if _get_item(db, table, match(lease.sub, lease.posting_key)) is not None:
        _park_work(db, table, lease, state="complete", reason="match_already_exists", clock=clock)
        return "match_already_exists"
    if _get_item(db, table, subscription(lease.sub, source_id)) is None:
        _park_work(db, table, lease, state="failed", reason="unsubscribed", clock=clock)
        return "unsubscribed"
    post = _get_item(db, table, posting(lease.posting_key))
    if not _is_posting_eligible(post, now_epoch=now_epoch):
        _park_work(db, table, lease, state="failed", reason="posting_expired", clock=clock)
        return "posting_expired"
    fresh_settings = _get_item(db, table, settings(lease.sub))
    if not matches_user_filters(post, fresh_settings):
        _park_work(db, table, lease, state="failed", reason="filtered", clock=clock)
        return "filtered"
    if any(fresh_settings.get(attr) != previous_settings.get(attr) for attr in _SETTINGS_GUARD_ATTRS):
        return "retry_settings"
    _park_work(db, table, lease, state="pending", reason="bank_changed", clock=clock)
    return "bank_changed"


def make_match_handoff(db, table, *, clock=time.time):
    """Return a JDM-T06 process_ranking_batch handoff callback that commits Matches."""
    def handoff(lease, payload, doc_condition):
        return create_match(db, table, lease, payload, doc_condition, clock=clock)

    return handoff
