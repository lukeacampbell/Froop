"""WEB-T09: marking a match as applied (DB-I04: "API owns `appliedAt`").

The table is passed in, so this is unit-testable with moto. Every key comes from
`froop_keys`, built from the caller's `sub`, so a student can only reach their own
matches. Both writes are conditional on the match existing and touch `appliedAt` only,
so they never create a match and never change its delivery state.
"""
from datetime import datetime, timezone

import froop_keys
from botocore.exceptions import ClientError

from .errors import ApiError


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _no_such_match() -> ApiError:
    # One answer for a missing match and another student's match (WEB-005).
    return ApiError(404, "not_found", "No such match.")


class AppliedStore:
    def __init__(self, table, *, clock=_now):
        self.table, self.clock = table, clock

    def _key(self, sub: str, posting_key: str) -> dict:
        try:
            return froop_keys.match(sub, posting_key)
        except ValueError:
            raise _no_such_match() from None

    def mark_applied(self, sub: str, posting_key: str) -> str:
        """`PUT .../applied`: set `appliedAt` once, and return the first value on a repeat."""
        key = self._key(sub, posting_key)
        now = self.clock()
        # One atomic write: set it only if absent, and read back the stored value (ALL_NEW: UPDATED_NEW omits an unchanged attribute). No second
        # read, so a concurrent DELETE can't turn an existing match into a 404.
        try:
            response = self.table.update_item(
                Key=key,
                UpdateExpression="SET appliedAt = if_not_exists(appliedAt, :now)",
                ConditionExpression="attribute_exists(PK)",
                ExpressionAttributeValues={":now": now},
                ReturnValues="ALL_NEW",
            )
        except ClientError as error:
            if error.response["Error"]["Code"] != "ConditionalCheckFailedException":
                raise
            raise _no_such_match() from None
        return response["Attributes"]["appliedAt"]

    def clear_applied(self, sub: str, posting_key: str) -> None:
        """`DELETE .../applied`: clear `appliedAt`, whether or not it was set."""
        key = self._key(sub, posting_key)
        try:
            self.table.update_item(Key=key, UpdateExpression="REMOVE appliedAt",
                                   ConditionExpression="attribute_exists(PK)")
        except ClientError as error:
            if error.response["Error"]["Code"] != "ConditionalCheckFailedException":
                raise
            raise _no_such_match() from None
