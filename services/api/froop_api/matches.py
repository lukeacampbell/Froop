"""WEB-T08: the matches feed and one match (WEB-006, WEB-007, DB-I03, DB-I04, DEL-I01).

The table, the S3 client, and the link signer are passed in, so this is unit-testable with
moto and a fake (root AGENTS.md). Every key comes from `froop_keys`, built from the caller's
`sub`, so a student can only reach their own matches. `regenerating`
(criterion 8) comes from the match's active regeneration request (DB-I04 amendment A).
"""
import base64
import json
import re
import time

import froop_keys

from .errors import ApiError

DEFAULT_LIMIT = 25
MAX_LIMIT = 100
FEED_DISPLAY_FIELDS = ("title", "company", "location")
# BatchGetItem can return UnprocessedKeys under throttling: retry them a bounded number of
# times with exponential backoff, then fail the request cleanly.
BATCH_ATTEMPTS = 5
BATCH_BASE_DELAY = 0.05
_CURSOR_KEYS = ("PK", "SK", "GSI3PK", "GSI3SK")
_GSI3SK = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{3}Z#[A-Za-z0-9._-]{1,200}")
_GENERATION_FILE = re.compile(r"g(\d+)\.pdf")


def _no_such_match() -> ApiError:
    # One answer for a missing match and another student's match (WEB-005).
    return ApiError(404, "not_found", "No such match.")


def _bad_cursor() -> ApiError:
    return ApiError(400, "invalid_cursor", "The cursor is not valid.")


# --- The cursor (criterion 2) ------------------------------------------------------

def encode_cursor(position: dict) -> str:
    """The GSI3 position after the last item of a page, as opaque text (WEB-006)."""
    raw = json.dumps({name: position[name] for name in _CURSOR_KEYS}, separators=(",", ":"))
    return base64.urlsafe_b64encode(raw.encode()).decode().rstrip("=")


def decode_cursor(cursor: str, sub: str) -> dict:
    """The GSI3 position, or a 400 unless it is well formed and the caller's own.

    No signing secret is needed: DynamoDB would accept any position, so the API accepts
    only one whose `GSI3PK` is the caller's, and whose base key is the caller's too."""
    try:
        position = json.loads(base64.urlsafe_b64decode(cursor + "=" * (-len(cursor) % 4)))
    except (ValueError, UnicodeError):
        raise _bad_cursor() from None
    if not isinstance(position, dict) or set(position) != set(_CURSOR_KEYS):
        raise _bad_cursor()
    if not all(isinstance(value, str) for value in position.values()):
        raise _bad_cursor()
    if position["GSI3PK"] != froop_keys.matches_gsi3pk(sub) or position["PK"] != froop_keys.user_pk(sub):
        raise _bad_cursor()
    if not position["SK"].startswith("MATCH#") or not _GSI3SK.fullmatch(position["GSI3SK"]):
        raise _bad_cursor()
    posting_key = position["SK"].removeprefix("MATCH#")
    if position["GSI3SK"].split("#", 1)[1] != posting_key:
        raise _bad_cursor()
    try:
        froop_keys.match(sub, posting_key)
    except ValueError:
        raise _bad_cursor() from None
    return position


# --- Display fields of the feed (DB-Q11) ----------------------------------------------

def read_display_fields(table, sub: str, gsi_items: list[dict], sleep=time.sleep) -> dict[str, dict]:
    """`{postingKey: {title, company, location}}` for one page of the feed (DB-Q11).

    Luke Campbell accepted option 1 (2026-12-06): a match carries top-level `title`, `company`,
    and `location`, and GSI3 projects them, so the page query already holds them. Until that
    schema is deployed, and for a match created before the Matcher copies the fields (JDM-T07),
    a GSI3 item lacks them. This function therefore takes each item's own projected values when
    all three are there, and reads only the other items' `postingSnapshot` from the base table,
    in one BatchGetItem. It works before and after the projection exists, and a page whose items
    all carry the fields makes no second read.
    """
    found: dict[str, dict] = {}
    unprojected = []
    for item in gsi_items:
        if all(field in item for field in FEED_DISPLAY_FIELDS):
            found[posting_key_of(item)] = {field: item[field] or "" for field in FEED_DISPLAY_FIELDS}
        else:
            unprojected.append(item)
    if unprojected:
        found.update(_read_snapshot_fields(table, sub, unprojected, sleep))
    return {posting_key_of(item): found[posting_key_of(item)] for item in gsi_items}


def _read_snapshot_fields(table, sub: str, gsi_items: list[dict], sleep=time.sleep) -> dict[str, dict]:
    """The three display strings of `postingSnapshot`, for matches whose GSI3 item doesn't carry them."""
    keys = [froop_keys.match(sub, posting_key_of(item)) for item in gsi_items]
    found: dict[str, dict] = {}
    names = {"#snap": "postingSnapshot", "#key": "postingKey", **{f"#{f}": f for f in FEED_DISPLAY_FIELDS}}
    # `postingKey` is the match's own top-level attribute (DB-I04 "Match core"); a projection
    # drops the sort key, and a batch's answers come back in no fixed order.
    projection = ", ".join(["#key", *(f"#snap.#{f}" for f in FEED_DISPLAY_FIELDS)])
    pending = keys
    attempt = 0
    while pending:
        if attempt:
            if attempt >= BATCH_ATTEMPTS:
                raise ApiError(500, "internal_error", "Something went wrong.")
            sleep(BATCH_BASE_DELAY * 2 ** (attempt - 1))
        attempt += 1
        response = table.meta.client.batch_get_item(RequestItems={table.name: {
            "Keys": pending, "ProjectionExpression": projection, "ExpressionAttributeNames": names,
        }})
        for item in response["Responses"].get(table.name, []):
            snapshot = item.get("postingSnapshot") or {}
            found[item["postingKey"]] = {f: snapshot.get(f) or "" for f in FEED_DISPLAY_FIELDS}
        pending = response.get("UnprocessedKeys", {}).get(table.name, {}).get("Keys", [])
    return {posting_key_of(item): found.get(posting_key_of(item), dict.fromkeys(FEED_DISPLAY_FIELDS, ""))
            for item in gsi_items}


def posting_key_of(item: dict) -> str:
    return item["SK"].removeprefix("MATCH#")


# --- The store -----------------------------------------------------------------------

class MatchStore:
    def __init__(self, table, s3, resumes_bucket, signer, *, sleep=time.sleep):
        self.table, self.s3, self.bucket, self.signer, self.sleep = table, s3, resumes_bucket, signer, sleep

    def list_matches(self, sub: str, limit: int = DEFAULT_LIMIT, cursor: str | None = None) -> dict:
        """`GET /matches`: one page, newest first (criteria 1 and 2)."""
        if not 1 <= limit <= MAX_LIMIT:
            raise ApiError(400, "invalid_request", "limit must be from 1 to 100.")
        query = {
            "IndexName": "GSI3",
            "KeyConditionExpression": "GSI3PK = :pk",
            "ExpressionAttributeValues": {":pk": froop_keys.matches_gsi3pk(sub)},
            "ScanIndexForward": False,
            # One more than the page, so a last page that is exactly full has no cursor.
            "Limit": limit + 1,
        }
        if cursor is not None:
            query["ExclusiveStartKey"] = decode_cursor(cursor, sub)
        # DynamoDB can end a page early (1 MiB) before `Limit` items, with a LastEvaluatedKey.
        # Keep querying from there until there are limit + 1 items or the partition is exhausted,
        # so "more" is true exactly when an item exists past this page.
        found = []
        while True:
            result = self.table.query(**{**query, "Limit": limit + 1 - len(found)})
            found += result["Items"]
            if len(found) > limit or "LastEvaluatedKey" not in result:
                break
            query["ExclusiveStartKey"] = result["LastEvaluatedKey"]
        page, more = found[:limit], len(found) > limit
        display = read_display_fields(self.table, sub, page, self.sleep) if page else {}
        body = {"items": [{
            "postingKey": posting_key_of(item),
            **display[posting_key_of(item)],
            "createdAt": item.get("createdAt"),
            "appliedAt": item.get("appliedAt"),
            "renderStatus": item.get("renderStatus"),
        } for item in page]}
        if more:
            body["nextCursor"] = encode_cursor(page[-1])
        return body

    def get_match(self, sub: str, posting_key: str) -> dict:
        """`GET /matches/{postingKey}`: the match's own posting, delivery state, and signed links."""
        try:
            key = froop_keys.match(sub, posting_key)
        except ValueError:
            raise _no_such_match() from None
        item = self.table.get_item(Key=key, ConsistentRead=True).get("Item")
        if not item:
            raise _no_such_match()
        snapshot = item.get("postingSnapshot") or {}
        folder = f"resume/{sub}/{posting_key}/"
        current_key = item.get("pdfKey") if item.get("renderStatus") == "rendered" else None
        resume = self._link(sub, folder, current_key) if current_key else None
        earlier = [self._link(sub, folder, pdf) for pdf in self._pdfs(folder) if pdf != current_key]
        return {
            "postingKey": posting_key,
            "posting": {f: snapshot.get(f) or "" for f in ("title", "company", "location", "applyUrl", "description", "attribution")},
            "createdAt": item.get("createdAt"),
            "appliedAt": item.get("appliedAt"),
            "renderStatus": item.get("renderStatus"),
            "renderReason": item.get("renderReason"),
            "notifyStatus": item.get("notifyStatus"),
            "resume": resume,
            "earlierResumes": earlier,
            # WEB-T08 criterion 8: the Matcher sets this when it admits a regeneration and
            # removes it when the work ends (DB-I04 amendment A).
            "regenerating": bool(item.get("activeRegenerationRequestId")),
        }

    def _pdfs(self, folder: str) -> list[str]:
        """Every resume PDF in the match's folder, newest generation first (DEL-I01, DEL-009)."""
        keys = []
        for page in self.s3.get_paginator("list_objects_v2").paginate(Bucket=self.bucket, Prefix=folder):
            keys += [obj["Key"] for obj in page.get("Contents", [])
                     if _GENERATION_FILE.fullmatch(obj["Key"].removeprefix(folder))]
        return sorted(keys, key=lambda k: int(_GENERATION_FILE.fullmatch(k.removeprefix(folder)).group(1)), reverse=True)

    def _link(self, sub: str, folder: str, pdf_key: str) -> dict:
        """A signed link for one PDF. The path must be a generation file in this match's own folder."""
        file = _GENERATION_FILE.fullmatch(pdf_key.removeprefix(folder)) if pdf_key.startswith(folder) else None
        if file is None:
            raise RuntimeError("A resume key is outside its match's folder")
        url, expires_at = self.signer.sign(sub, pdf_key)
        return {"generation": int(file.group(1)), "url": url, "expiresAt": expires_at}
