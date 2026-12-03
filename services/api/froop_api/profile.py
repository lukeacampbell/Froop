"""WEB-T05: reading, creating, and updating a student's Profile and Settings (WEB-003, DB-I05).

The table and the Cognito client are passed in, so this is unit-testable with moto
and a fake (root AGENTS.md). Every key comes from `froop_keys`, built from the
caller's `sub`, so one student can't reach another's items.
"""
from datetime import datetime, timezone

import froop_keys
from botocore.exceptions import ClientError

from .errors import ApiError
from .settings import FILTER_LISTS, default_settings


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _response(profile: dict, settings: dict) -> dict:
    """The shape of `GET /me` and `PUT /me` (WEB-I01)."""
    return {
        "profile": {"email": profile["email"]},
        "settings": {
            "deliveryMode": settings["deliveryMode"],
            **{name: list(settings[name]) for name in FILTER_LISTS},
        },
    }


class ProfileStore:
    def __init__(self, table, cognito, user_pool_id, *, clock=_now):
        self.table, self.cognito, self.user_pool_id, self.clock = table, cognito, user_pool_id, clock

    def _read(self, sub):
        profile = self.table.get_item(Key=froop_keys.profile(sub), ConsistentRead=True).get("Item")
        settings = self.table.get_item(Key=froop_keys.settings(sub), ConsistentRead=True).get("Item")
        return profile, settings

    def _verified_email(self, sub) -> str:
        """The student's verified email address, from Cognito.

        The user pool signs students in by email, so the `sub` is what Cognito's admin
        calls accept as the username. The API never reads the token for this.
        """
        user = self.cognito.admin_get_user(UserPoolId=self.user_pool_id, Username=sub)
        attributes = {a["Name"]: a["Value"] for a in user.get("UserAttributes", [])}
        if attributes.get("email_verified") != "true" or not attributes.get("email"):
            raise ApiError(409, "email_not_verified", "Verify your email address, then sign in again.")
        return attributes["email"]

    def get_or_create(self, sub) -> dict:
        """`GET /me`: the stored values, creating both items the first time (WEB-003)."""
        profile, settings = self._read(sub)
        if profile and settings:
            return _response(profile, settings)

        now = self.clock()
        new_profile = froop_keys.check_item({
            **froop_keys.profile(sub), "itemType": "Profile", "sub": sub,
            "email": self._verified_email(sub), "createdAt": now, "updatedAt": now,
        })
        new_settings = froop_keys.check_item({
            **froop_keys.settings(sub), "itemType": "Settings", **default_settings(), "updatedAt": now,
        })
        try:
            # Both or neither, and only if neither exists yet.
            self.table.meta.client.transact_write_items(TransactItems=[
                {"Put": {"TableName": self.table.name, "Item": item, "ConditionExpression": "attribute_not_exists(PK)"}}
                for item in (new_profile, new_settings)
            ])
            return _response(new_profile, new_settings)
        except ClientError as error:
            if error.response["Error"]["Code"] != "TransactionCanceledException":
                raise
        # Another request created them first. Return what it stored.
        profile, settings = self._read(sub)
        if not (profile and settings):
            raise RuntimeError("Profile and Settings are out of step")
        return _response(profile, settings)

    def replace_settings(self, sub, settings: dict) -> dict:
        """`PUT /me`: replace the whole Settings item with already-validated settings (WEB-008)."""
        current = self.get_or_create(sub)  # a student always has a Profile before they have Settings
        item = froop_keys.check_item({
            **froop_keys.settings(sub), "itemType": "Settings", **settings, "updatedAt": self.clock(),
        })
        self.table.put_item(Item=item)
        return {"profile": current["profile"], "settings": _response({"email": ""}, item)["settings"]}
