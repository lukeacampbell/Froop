"""DB-T02: every DynamoDB key and index key in the Froop table.

Formats come from DB-I01 to DB-I05, DB-I04 amendment A (regeneration), DB-I04
amendment B revision 2 (Jobicy), and DB-I04 amendment D (the recovery checkpoint, Proposed). Every builder validates its inputs, so a bad value
fails here instead of writing a key nobody can query.
"""
import re
from datetime import datetime, timedelta, timezone

JOBICY_SOURCE_ID = "jobicy.engineering"
CATALOG = "CATALOG"
META = "META"
PENDING_PREFIX = "PENDING#"
DAILY_SEND_HOUR_UTC = 13  # DEL-020
DIGEST_MODES = ("hourly", "daily")

_SAFE_KEY = re.compile(r"[A-Za-z0-9._-]{1,200}")  # posting keys, source IDs (DEL-Q15)
_SUB = re.compile(r"[A-Za-z0-9-]{1,128}")  # Cognito sub
_ID = re.compile(r"[A-Za-z0-9._:-]{1,200}")  # docId, workId, attemptId, DOC# parts
_HOUR = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}")
_DATE = re.compile(r"\d{4}-\d{2}-\d{2}")
_PUBLISHED = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z")
_UUID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")  # a request ID, lower case
_SWEEP = re.compile(r"[a-z0-9_-]{1,64}")  # a recovery sweep name (amendment D)
_CREATED = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(\.\d{1,6})?Z")


def _check(value, pattern, what):
    if not isinstance(value, str) or not pattern.fullmatch(value):
        raise ValueError(f"Invalid {what}: {value!r}")
    return value


def canonical_created_at(created_at):
    """`createdAt` as it appears in a sort key: exactly millisecond precision, `…:ss.mmmZ`.

    Sort keys compare as strings, and `Z` sorts after `.`, so a whole-second value
    would sort after a fractional one in the same second. Every sort key that holds
    `createdAt` (GSI3SK, GSI2SK) uses this form. Extra digits are truncated, not rounded.
    """
    _check(created_at, _CREATED, "createdAt (ISO 8601 UTC)")
    seconds, fraction = created_at[:19], created_at[19:-1]
    try:
        datetime.strptime(seconds, "%Y-%m-%dT%H:%M:%S")
    except ValueError:
        raise ValueError(f"Invalid createdAt (not a real date and time): {created_at!r}") from None
    millis = (fraction[1:] + "000")[:3]
    return f"{seconds}.{millis}Z"


# --- Users (DB-I05, DB-I02) ---------------------------------------------------

def user_pk(sub):
    return f"USER#{_check(sub, _SUB, 'sub')}"


def profile(sub):
    return {"PK": user_pk(sub), "SK": "PROFILE"}


def settings(sub):
    return {"PK": user_pk(sub), "SK": "SETTINGS"}


def doc(sub, *parts):
    """An experience item, `DOC#{part}#{part}…`. Only libs/experience_bank writes these (EB-010)."""
    if not parts:
        raise ValueError("A DOC# key needs at least one part")
    return {"PK": user_pk(sub), "SK": "DOC#" + "#".join(_check(p, _ID, "DOC# part") for p in parts)}


# --- Sources and subscriptions (DB-I04, revision 2) -----------------------------

def source_pk(source_id):
    return f"SOURCE#{_check(source_id, _SAFE_KEY, 'source ID')}"


def source_meta(source_id):
    """Source META, listed in the catalog through GSI1 `CATALOG` (DB-AP06)."""
    return {"PK": source_pk(source_id), "SK": META, "GSI1PK": CATALOG, "GSI1SK": source_pk(source_id)}


def subscribers_gsi1pk(source_id):
    return f"{source_pk(source_id)}#SUBSCRIBERS"


def subscription(sub, source_id):
    """`USER#{sub}` / `SUB#{sourceId}`, findable from the source through GSI1 (DB-AP05)."""
    return {"PK": user_pk(sub), "SK": f"SUB#{_check(source_id, _SAFE_KEY, 'source ID')}",
            "GSI1PK": subscribers_gsi1pk(source_id), "GSI1SK": user_pk(sub)}


def discovery_checkpoint(source_id=JOBICY_SOURCE_ID):
    return {"PK": source_pk(source_id), "SK": "DISCOVERY"}


def pending_discovery_item(source_id, posting_key):
    """A pending discovery (revision 2): created with a new posting, deleted once matched."""
    return {"PK": source_pk(source_id), "SK": PENDING_PREFIX + _check(posting_key, _SAFE_KEY, "posting key")}


# --- Postings -------------------------------------------------------------------

def jobicy_posting_key(job_id):
    if type(job_id) is not int or job_id <= 0:
        raise ValueError("Jobicy ID must be a positive integer")
    return f"jobicy.{job_id}"


def posting(posting_key):
    return {"PK": f"POSTING#{_check(posting_key, _SAFE_KEY, 'posting key')}", "SK": META}


def recent_postings_gsi1pk(source_id):
    return f"{source_pk(source_id)}#POSTINGS"


def recent_postings_gsi1(source_id, published_at, posting_key):
    """GSI1 keys on every posting, newest published first when queried descending (DB-AP23)."""
    _check(published_at, _PUBLISHED, "publishedAt (YYYY-MM-DDTHH:mm:ssZ)")
    return {"GSI1PK": recent_postings_gsi1pk(source_id),
            "GSI1SK": f"{published_at}#{_check(posting_key, _SAFE_KEY, 'posting key')}"}


# --- Matches (DB-I03, DB-I04) -----------------------------------------------------

def match(sub, posting_key):
    return {"PK": user_pk(sub), "SK": f"MATCH#{_check(posting_key, _SAFE_KEY, 'posting key')}"}


def matches_gsi3pk(sub):
    return f"{user_pk(sub)}#MATCHES"


def match_feed_gsi3(sub, created_at, posting_key):
    """A student's matches, newest first when queried descending (DB-AP08). `createdAt` is canonical."""
    created_at = canonical_created_at(created_at)
    return {"GSI3PK": matches_gsi3pk(sub), "GSI3SK": f"{created_at}#{_check(posting_key, _SAFE_KEY, 'posting key')}"}


def next_digest_window(mode, now):
    """The send window a new match belongs to (DEL-020): the next hourly or 13:00 UTC send."""
    if mode not in DIGEST_MODES:
        raise ValueError(f"Invalid digest mode: {mode!r}")
    now = _utc(now)
    if mode == "hourly":
        return utc_hour(now.replace(minute=0, second=0, microsecond=0) + timedelta(hours=1))
    send = now.replace(hour=DAILY_SEND_HOUR_UTC, minute=0, second=0, microsecond=0)
    return utc_date(send if now < send else send + timedelta(days=1))


def digest_bucket_gsi2pk(mode, window):
    _check(window, _HOUR if mode == "hourly" else _DATE, f"{mode} digest window")
    if mode not in DIGEST_MODES:
        raise ValueError(f"Invalid digest mode: {mode!r}")
    return f"DIGEST#{mode}#{window}"


def digest_mark_gsi2(mode, now, sub, created_at, posting_key):
    """The GSI2 keys the Matcher sets on a digest-mode match (DEL-020, DB-I03)."""
    created_at = canonical_created_at(created_at)
    return {"GSI2PK": digest_bucket_gsi2pk(mode, next_digest_window(mode, now)),
            "GSI2SK": f"{_check(sub, _SUB, 'sub')}#{created_at}#{_check(posting_key, _SAFE_KEY, 'posting key')}"}


def digest_send(sub, mode, window):
    """One student's digest email for one send window (DEL-027, Proposed). Created once, so a
    second run of the window sends that student nothing; its matches wait for the next send."""
    return {"PK": user_pk(sub), "SK": f"DIGESTSEND#{digest_bucket_gsi2pk(mode, window).removeprefix('DIGEST#')}"}


# --- Work and budget (DB-I04) -------------------------------------------------------

def work(sub, work_id):
    return {"PK": user_pk(sub), "SK": f"WORK#{_check(work_id, _ID, 'work ID')}"}


# --- Regeneration (DB-I04 amendment A) ----------------------------------------------

def upload_regeneration_work_id(doc_id):
    """The work ID of the command an upload with `regenerate: true` creates (JDM-I05)."""
    return f"regen-upload:{_check(doc_id, _ID, 'docId')}"


def match_regeneration_work_id(request_id, posting_key):
    """The work ID of one match's regeneration. `request_id` is the parent request: the
    Idempotency-Key UUID of a per-match command, or the upload command's work ID
    (`regen-upload:{docId}`) for a child of an upload's fan-out (amendment A, JDM-I05)."""
    return f"regen:{_parent_request_id(request_id)}:{_check(posting_key, _SAFE_KEY, 'posting key')}"


def _parent_request_id(request_id):
    if isinstance(request_id, str) and request_id.startswith("regen-upload:"):
        upload_regeneration_work_id(request_id.removeprefix("regen-upload:"))
        return request_id
    return _check(request_id, _UUID, "request ID")


def regeneration_request(sub, request_id):
    """The request-key item (`RegenerationRequest`): it tells a replayed Idempotency-Key from a reused one."""
    return {"PK": user_pk(sub), "SK": f"REGENREQ#{_check(request_id, _UUID, 'request ID')}"}


# --- Recovery checkpoint (DB-I04 amendment D, Proposed) ------------------------------

SYSTEM_JDM = "SYSTEM#JDM"
MATCHER_RECOVERY_SWEEP = "matcher"  # the JDM-T10 recovery worker (OPS-I05)


def recovery_checkpoint(sweep=MATCHER_RECOVERY_SWEEP):
    """`SYSTEM#JDM` / `RECOVERY#{sweep}` (`RecoveryCheckpoint`): one paginated recovery scan's
    saved `lastEvaluatedKey`, fenced by `leaseOwner` and `leaseGeneration` (DB-AP26). No index keys."""
    return {"PK": SYSTEM_JDM, "SK": f"RECOVERY#{_check(sweep, _SWEEP, 'recovery sweep')}"}


def cost_reservation(sub, attempt_id):
    return {"PK": user_pk(sub), "SK": f"COSTRES#{_check(attempt_id, _ID, 'attempt ID')}"}


def user_cost_hour(sub, hour):
    return {"PK": user_pk(sub), "SK": f"COST#HOUR#{_check(hour, _HOUR, 'UTC hour')}"}


def platform_cost_hour(hour):
    return {"PK": f"COST#HOUR#{_check(hour, _HOUR, 'UTC hour')}", "SK": META}


def platform_cost_day(date):
    return {"PK": f"COST#DAY#{_check(date, _DATE, 'UTC date')}", "SK": META}


# --- Time helpers --------------------------------------------------------------------

def _utc(moment):
    if not isinstance(moment, datetime) or moment.tzinfo is None:
        raise ValueError("Use a timezone-aware datetime")
    return moment.astimezone(timezone.utc)


def utc_hour(moment):
    return _utc(moment).strftime("%Y-%m-%dT%H")


def utc_date(moment):
    return _utc(moment).strftime("%Y-%m-%d")
