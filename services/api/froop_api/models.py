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


class MatchSummary(BaseModel):
    """One match in the feed (WEB-I01)."""

    postingKey: str
    title: str
    company: str
    location: str
    createdAt: str | None = None
    appliedAt: str | None = None
    renderStatus: str | None = None


class MatchesOut(BaseModel):
    """`GET /matches`: `nextCursor` is absent on the last page (WEB-006)."""

    items: list[MatchSummary]
    nextCursor: str | None = None


class PostingOut(BaseModel):
    title: str
    company: str
    location: str
    applyUrl: str
    description: str
    # WEB-T17 (WEB-Q10): where the listing came from, such as "Jobicy"; empty when the copy has none.
    attribution: str


class ResumeLink(BaseModel):
    generation: int
    url: str
    expiresAt: str


class MatchOut(BaseModel):
    """`GET /matches/{postingKey}` (WEB-I01). `regenerating` is true while the match has an
    active regeneration request (DB-I04 amendment A)."""

    postingKey: str
    posting: PostingOut
    createdAt: str | None = None
    appliedAt: str | None = None
    renderStatus: str | None = None
    renderReason: str | None = None
    notifyStatus: str | None = None
    resume: ResumeLink | None = None
    earlierResumes: list[ResumeLink]
    regenerating: bool = False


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


class RegenerateOut(BaseModel):
    """`POST /matches/{postingKey}/regenerate` (WEB-I01): 202 with the Idempotency-Key as `requestId`."""

    requestId: str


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
