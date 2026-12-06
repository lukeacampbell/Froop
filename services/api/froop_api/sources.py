"""WEB-T07: the one Jobicy feed and the caller's subscription to it (WEB-015, JDM-I01 amendment A).

The table is passed in, so this is unit-testable with moto (root AGENTS.md). Every key
comes from `froop_keys`. The API reads the feed's Source record only (DB-I04 amendment B
revision 2), never its `DISCOVERY` item, and writes only the caller's Subscription item.
The worker creates a first subscriber's backlog work, so no Work item is written here.
"""
from datetime import datetime, timezone
from decimal import Decimal

import froop_keys
from botocore.exceptions import ClientError

from .errors import ApiError

SOURCE_ID = froop_keys.JOBICY_SOURCE_ID
# Shown when the worker hasn't created the Source record yet (JDM-T13 seeds it on its first run).
DEFAULT_DISPLAY_NAME = "Jobicy engineering"
PROVIDER = "jobicy"


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _iso(value):
    """The worker stores epoch seconds (DB-I04 amendment B revision 2); the API answers in ISO 8601 UTC."""
    if value is None:
        return None
    if isinstance(value, (int, Decimal)):
        return datetime.fromtimestamp(int(value), timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    return str(value)


def primary_key(key: dict) -> dict:
    """Only PK and SK. GetItem and DeleteItem reject index attributes in `Key` (moto doesn't)."""
    return {"PK": key["PK"], "SK": key["SK"]}


class SourceStore:
    def __init__(self, table, *, clock=_now):
        self.table, self.clock = table, clock

    def _require_feed(self, source_id: str) -> None:
        # Any other source ID is 404 before anything is read or written (criterion 5).
        if source_id != SOURCE_ID:
            raise ApiError(404, "not_found", "No such source.")

    def list_sources(self, sub: str) -> dict:
        """`GET /sources`: the one catalog feed, marked with the caller's subscription."""
        meta = self.table.get_item(Key=primary_key(froop_keys.source_meta(SOURCE_ID))).get("Item") or {}
        subscribed = "Item" in self.table.get_item(Key=primary_key(froop_keys.subscription(sub, SOURCE_ID)), ConsistentRead=True)
        return {
            "catalog": [{
                "sourceId": SOURCE_ID,
                "displayName": meta.get("displayName", DEFAULT_DISPLAY_NAME),
                "provider": meta.get("provider", PROVIDER),
                "visibility": "catalog",
                "subscribed": subscribed,
                "lastSuccessAt": _iso(meta.get("lastSuccessAt")),
                "lastErrorCode": meta.get("lastErrorCode"),
            }],
            "private": [],
        }

    def subscribe(self, sub: str, source_id: str) -> None:
        """`POST /subscriptions/{sourceId}`: a conditional write, 409 if it already exists."""
        self._require_feed(source_id)
        item = froop_keys.check_item({
            **froop_keys.subscription(sub, source_id),
            "itemType": "Subscription", "sourceId": source_id, "createdAt": self.clock(),
        })
        try:
            self.table.put_item(Item=item, ConditionExpression="attribute_not_exists(PK)")
        except ClientError as error:
            if error.response["Error"]["Code"] != "ConditionalCheckFailedException":
                raise
            raise ApiError(409, "already_subscribed", "You are already subscribed to this source.") from None

    def unsubscribe(self, sub: str, source_id: str) -> None:
        """`DELETE /subscriptions/{sourceId}`: idempotent. Historical matches stay (JDM-I01)."""
        self._require_feed(source_id)
        self.table.delete_item(Key=primary_key(froop_keys.subscription(sub, source_id)))
