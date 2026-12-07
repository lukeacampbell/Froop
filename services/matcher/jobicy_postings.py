"""JDM-T13: Matcher helpers for Jobicy recent-posting queries, retention eligibility, and pending items."""
from datetime import datetime, timezone
from decimal import Decimal
import re
import time
import unicodedata

from boto3.dynamodb.types import TypeDeserializer, TypeSerializer

from froop_keys import (
    JOBICY_SOURCE_ID,
    PENDING_PREFIX,
    pending_discovery_item,
    posting,
    recent_postings_gsi1pk,
    source_pk,
)

RECENT_WINDOW_DAYS = 7
MAX_ENROLLMENT_MATCHES = 25

_CANONICAL_UTC = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z")
_serializer = TypeSerializer()
_deserializer = TypeDeserializer()


def _encode(item):
    return {k: _serializer.serialize(v) for k, v in item.items()}


def _decode(item):
    return {k: _deserializer.deserialize(v) for k, v in item.items()}


def _utc_iso(epoch):
    return datetime.fromtimestamp(int(epoch), tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _whole_int(value):
    if isinstance(value, (int, Decimal)) and not isinstance(value, bool) and int(value) == value:
        return int(value)
    return None


def normalize_filter_text(value):
    """Apply JDM-009 text normalization: NFKC, casefold, trim, collapse whitespace."""
    if not isinstance(value, str):
        return ""
    return " ".join(unicodedata.normalize("NFKC", value).casefold().split())


def matches_user_filters(row, user_settings):
    """Apply DB-I05 / JDM-009 literal substring filters. Missing Settings means no work."""
    if not isinstance(user_settings, dict):
        return False
    title = normalize_filter_text(row.get("title"))
    location = normalize_filter_text(row.get("location"))
    for excluded in user_settings.get("titleExcludes") or ():
        term = normalize_filter_text(excluded)
        if term and term in title:
            return False
    title_includes = [normalize_filter_text(t) for t in (user_settings.get("titleIncludes") or ())]
    title_includes = [t for t in title_includes if t]
    if title_includes and not any(term in title for term in title_includes):
        return False
    location_includes = [normalize_filter_text(t) for t in (user_settings.get("locationIncludes") or ())]
    location_includes = [t for t in location_includes if t]
    if location_includes:
        if not location or not any(term in location for term in location_includes):
            return False
    return True


def is_jobicy_posting_eligible(item, *, now, window_start_iso=None, has_pending=False):
    """Check DB-I04 amendment B revision 2 retention/eligibility rules without inferring active."""
    if not isinstance(item, dict):
        return False
    if item.get("itemType") != "Posting" or item.get("provider") != "jobicy":
        return False
    if item.get("availability") != "advertised":
        return False
    expires_at = _whole_int(item.get("expiresAt"))
    if expires_at is None or expires_at <= int(now):
        return False
    if has_pending:
        return True
    if window_start_iso is None:
        return False
    published_at = item.get("publishedAt")
    return isinstance(published_at, str) and bool(_CANONICAL_UTC.fullmatch(published_at)) and published_at >= window_start_iso


def _batch_get_postings(client, table, keys):
    by_pk = {}
    for offset in range(0, len(keys), 100):
        pending = [_encode({"PK": row["PK"], "SK": row["SK"]}) for row in keys[offset:offset + 100]]
        for attempt in range(4):
            resp = client.batch_get_item(RequestItems={table: {"Keys": pending, "ConsistentRead": True}})
            for raw in resp.get("Responses", {}).get(table, []):
                decoded = _decode(raw)
                by_pk[decoded["PK"]] = decoded
            unprocessed = resp.get("UnprocessedKeys", {}).get(table, {}).get("Keys")
            if not unprocessed:
                break
            if attempt == 3:
                raise RuntimeError("DynamoDB batch_get_item throttled while reading postings")
            pending = unprocessed
    return by_pk


def query_recent_eligible_postings(
    client,
    table,
    user_settings,
    *,
    source_id=JOBICY_SOURCE_ID,
    now=None,
    window_end=None,
    window_days=RECENT_WINDOW_DAYS,
    limit=MAX_ENROLLMENT_MATCHES,
    page_size=50,
):
    """Query DB-AP23 newest-published-first, paginate and filter before stopping at the limit."""
    if limit < 1 or window_days < 1 or page_size < 1:
        raise ValueError("limit, window_days, and page_size must be positive integers")
    if user_settings is None:
        return []
    now_epoch = int(time.time()) if now is None else int(now)
    end_epoch = now_epoch if window_end is None else int(window_end)
    window_start_iso = _utc_iso(end_epoch - window_days * 86400)
    end_exclusive = _utc_iso(end_epoch + 1)
    matches = []
    seen_pks = set()
    query = {
        "TableName": table,
        "IndexName": "GSI1",
        "KeyConditionExpression": "GSI1PK = :pk AND GSI1SK BETWEEN :cutoff AND :end",
        "ExpressionAttributeValues": _encode({
            ":pk": recent_postings_gsi1pk(source_id),
            ":cutoff": window_start_iso,
            ":end": end_exclusive,  # actual index keys append #postingKey, excluding this next second
        }),
        "ScanIndexForward": False,
        "Limit": page_size,
    }
    while len(matches) < limit:
        page = client.query(**query)
        candidates = []
        for raw in page.get("Items", []):
            projected = _decode(raw)
            pk = projected["PK"]
            if pk in seen_pks:
                continue
            seen_pks.add(pk)
            expires_at = _whole_int(projected.get("expiresAt"))
            if projected.get("availability") != "advertised":
                continue
            if expires_at is None or expires_at <= now_epoch:
                continue
            if not matches_user_filters(projected, user_settings):
                continue
            candidates.append(projected)
        if candidates:
            base_by_pk = _batch_get_postings(client, table, candidates)
            for candidate in candidates:
                base = base_by_pk.get(candidate["PK"])
                if not is_jobicy_posting_eligible(base, now=now_epoch, window_start_iso=window_start_iso):
                    continue
                if base["publishedAt"] != candidate["GSI1SK"].split("#", 1)[0] or not matches_user_filters(base, user_settings):
                    continue
                matches.append(base)
                if len(matches) >= limit:
                    break
        last_key = page.get("LastEvaluatedKey")
        if not last_key or len(matches) >= limit:
            break
        query["ExclusiveStartKey"] = last_key
    return matches


def list_pending_discoveries(client, table, *, source_id=JOBICY_SOURCE_ID, page_size=100):
    """Query DB-AP24 pending discovery markers with pagination."""
    if page_size < 1:
        raise ValueError("page_size must be positive")
    items = []
    query = {
        "TableName": table,
        "ConsistentRead": True,
        "KeyConditionExpression": "PK = :pk AND begins_with(SK, :prefix)",
        "ExpressionAttributeValues": _encode({":pk": source_pk(source_id), ":prefix": PENDING_PREFIX}),
        "Limit": page_size,
    }
    while True:
        page = client.query(**query)
        items.extend(_decode(raw) for raw in page.get("Items", []))
        last_key = page.get("LastEvaluatedKey")
        if not last_key:
            return items
        query["ExclusiveStartKey"] = last_key


def load_posting_for_pending(client, table, posting_key, *, now=None):
    """Resolve a pending posting strongly; missing or pre-TTL expired rows yield posting_expired."""
    now_epoch = int(time.time()) if now is None else int(now)
    resp = client.get_item(TableName=table, Key=_encode(posting(posting_key)), ConsistentRead=True)
    raw = resp.get("Item")
    if raw is None:
        return "posting_expired", None
    item = _decode(raw)
    if not is_jobicy_posting_eligible(item, now=now_epoch, has_pending=True):
        return "posting_expired", item
    return "eligible", item


def acknowledge_pending_discovery(client, table, posting_key, *, source_id=JOBICY_SOURCE_ID):
    """Delete one PendingDiscovery item after durable work or terminal posting_expired handling."""
    client.delete_item(TableName=table, Key=_encode(pending_discovery_item(source_id, posting_key)))
