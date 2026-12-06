"""WEB-T01: request bodies. Every model rejects fields it doesn't define (WEB-I01).

Names and types are fixed here. The limits on settings (WEB-008, DB-I05) are
checked in `settings.py`.
"""
from typing import Any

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


class AppliedOut(BaseModel):
    """`PUT /matches/{postingKey}/applied` (WEB-I01)."""

    appliedAt: str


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



class UploadLink(BaseModel):
    url: str
    fields: dict[str, str]


class UploadOut(BaseModel):
    """`POST /uploads` (WEB-I01): a presigned POST for one `.tex` file (EB-018, EB-019)."""

    docId: str
    upload: UploadLink
    expiresAt: str


class ExperienceOut(BaseModel):
    """`GET /experience` (WEB-I01). `reason` is present when the package gives one: always for
    a failed upload, and sometimes for a partial one (`parsed_with_unclassified`, EB-027). And
    `bank` only when there is one. `bank` is the package's `get_bank` result, unchanged."""

    status: str
    docId: str | None = None
    reason: str | None = None
    bank: dict[str, Any] | None = None


class SourceOut(BaseModel):
    sourceId: str
    displayName: str
    provider: str
    visibility: str
    subscribed: bool
    lastSuccessAt: str | None = None
    lastErrorCode: str | None = None


class SourcesOut(BaseModel):
    """`GET /sources` (WEB-I01, WEB-015): the one feed, and no private sources."""

    catalog: list[SourceOut]
    private: list[SourceOut]
