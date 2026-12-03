"""WEB-T01: request bodies. Every model rejects fields it doesn't define (WEB-I01).

Names and types are fixed here. The limits on settings (WEB-008, DB-I05) are
checked in `settings.py`.
"""
from pydantic import BaseModel, ConfigDict


class _Body(BaseModel):
    model_config = ConfigDict(extra="forbid")


class SettingsBody(_Body):
    deliveryMode: str
    titleIncludes: list[str]
    titleExcludes: list[str]
    locationIncludes: list[str]


class UploadBody(_Body):
    regenerate: bool = False


class ProfileOut(BaseModel):
    email: str


class SettingsOut(BaseModel):
    deliveryMode: str
    titleIncludes: list[str]
    titleExcludes: list[str]
    locationIncludes: list[str]


class MeOut(BaseModel):
    """`GET /me` and `PUT /me` (WEB-I01)."""

    profile: ProfileOut
    settings: SettingsOut
