"""DEL-T05: the Notifier Lambda, instant emails sent at most once.

The Renderer invokes it asynchronously with
`{schemaVersion: 1, mode: "instant", sub, postingKey, generation}` (DEL-021). It:
1. re-reads the match and stops unless it's `rendered`, at this `generation`, with
   `notifyStatus` `pending` (so a repeated invoke sends nothing);
2. reads the address from the Profile item (DB-I05) and the PDF from `pdfKey`;
3. claims the email: `pending` -> `sending` with a conditional write (DEL-018);
4. sends one raw MIME email through SES with the PDF attached (DEL-004);
5. records `sent`, or `failed` with the reason if SES rejected it. A match left in
   `sending` by a crash stays there and is never resent (DEL-022).
Logs carry sub, postingKey, and generation only: never addresses or posting text (OPS-I04).
Digest runs (hourly, daily) are in digest.py (DEL-T06). Logs and the EmailsSent metric go
through the shared helper, libs/froop_logging (OPS-T08, OPS-Q15).
"""
import os
from datetime import datetime, timezone

import boto3
from botocore.config import Config
from botocore.exceptions import ClientError

import froop_keys
from digest import parse_time, run_digest
from email_content import instant_email
from froop_logging import Logger, emit_metric
from signing import ResumeLinkSigner

SCHEMA_VERSION = 1
SERVICE = "notifier"


class UnsupportedEvent(Exception):
    """An event this Notifier can't read."""


def _now():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def send_instant(event, *, table, s3, ses, resumes_bucket, sender, clock=_now, log=None, metric=emit_metric):
    """Send one instant email. Returns the outcome; raises on errors worth retrying.

    `log` is a froop_logging Logger; `metric(name, value)` emits OPS-T08's EmailsSent."""
    _validate(event)
    sub, posting_key, generation = event["sub"], event["postingKey"], int(event["generation"])
    key = froop_keys.match(sub, posting_key)
    log = (log or Logger(SERVICE)).bind(mode="instant", sub=sub, postingKey=posting_key, generation=generation)

    def done(outcome, **extra):
        log.info(outcome, outcome=outcome, **extra)
        return outcome

    match = table.get_item(Key=key, ConsistentRead=True).get("Item")
    if not _sendable(match, generation):
        return done("nothing_to_send")

    profile = table.get_item(Key=froop_keys.profile(sub), ConsistentRead=True).get("Item") or {}
    if not profile.get("email"):
        _finish(table, key, generation, "pending", "failed", clock(), reason="no_email_address")
        return done("failed", reason="no_email_address")
    pdf = s3.get_object(Bucket=resumes_bucket, Key=match["pdfKey"])["Body"].read()  # raises: retried
    raw = instant_email(match.get("postingSnapshot") or {}, pdf, sender=sender, recipient=profile["email"])

    if not _claim(table, key, generation, clock()):
        return done("nothing_to_send")  # another attempt owns this email (DEL-018)
    try:
        ses.send_raw_email(Source=sender, Destinations=[profile["email"]], RawMessage={"Data": raw})
    except ClientError as err:  # SES didn't accept it: nothing was sent
        reason = _ses_reason(err, profile["email"])
        _finish(table, key, generation, "sending", "failed", clock(), reason=reason)
        return done("failed", reason=reason)
    metric("EmailsSent", 1)  # SES accepted it
    _finish(table, key, generation, "sending", "sent", clock())
    return done("sent")


def lambda_handler(event, context):
    """The Renderer's async invoke (instant), or a digest schedule (hourly, daily)."""
    mode = event.get("mode") if isinstance(event, dict) else None
    log = Logger(SERVICE).for_request(context)
    if mode == "instant":
        return {"outcome": send_instant(event, log=log, **_from_env())}
    if mode in ("hourly", "daily") and event.get("schemaVersion") == SCHEMA_VERSION:
        if not isinstance(event.get("scheduledTime"), str):
            raise UnsupportedEvent("A digest event needs scheduledTime")
        return run_digest(mode, parse_time(event["scheduledTime"]), log=log, **_digest_from_env())
    raise UnsupportedEvent(f"Unsupported event: mode {mode!r}")


def ses_client(**kwargs):
    """An SES client that sends each email once: the SDK never retries SendRawEmail.

    The `sending` claim stops a second run, but the SDK's own retries happen inside
    one run: if SES accepted an email and the response was lost, a retry would send
    it again (Luke Campbell's PR #25 review). A failed send is recorded as failed
    instead (DEL-022).
    """
    return boto3.client("ses", config=Config(retries={"mode": "standard", "total_max_attempts": 1}), **kwargs)


def _from_env():
    return {"table": boto3.resource("dynamodb").Table(os.environ["TABLE_NAME"]), "s3": boto3.client("s3"),
            "ses": ses_client(), "resumes_bucket": os.environ["RESUMES_BUCKET"],
            "sender": os.environ["SES_SENDER_ADDRESS"]}


_signer = None  # kept for the life of the instance, so the key is read once (OPS-014)


def _digest_from_env():
    global _signer
    ttl = int(os.environ["DIGEST_LINK_TTL_SECONDS"])
    if _signer is None:
        _signer = ResumeLinkSigner(boto3.client("secretsmanager"), os.environ["SIGNING_KEY_SECRET_ARN"],
                                   os.environ["CLOUDFRONT_KEY_PAIR_ID"], os.environ["RESUME_LINK_DOMAIN"], ttl)
    return {"table": boto3.resource("dynamodb").Table(os.environ["TABLE_NAME"]), "ses": ses_client(),
            "sender": os.environ["SES_SENDER_ADDRESS"], "signer": _signer, "link_days": max(1, ttl // 86400),
            "clock": lambda: datetime.now(timezone.utc)}


def _validate(event):
    if not isinstance(event, dict) or event.get("schemaVersion") != SCHEMA_VERSION:
        raise UnsupportedEvent("Unsupported schemaVersion")
    if event.get("mode") != "instant":
        raise UnsupportedEvent(f"Unsupported mode: {event.get('mode')!r}")
    for field in ("sub", "postingKey", "generation"):
        if field not in event:
            raise UnsupportedEvent(f"Missing field: {field}")


def _sendable(match, generation):
    return bool(match) and match.get("renderStatus") == "rendered" and int(match.get("generation", -1)) == generation \
        and match.get("notifyStatus") == "pending" and bool(match.get("pdfKey"))


_SENDABLE = "generation = :g AND renderStatus = :rendered AND notifyStatus = :from"


def _claim(table, key, generation, now):
    """DEL-018 step 1: pending -> sending. If this write fails, nothing is sent."""
    try:
        table.update_item(Key=key, UpdateExpression="SET notifyStatus = :to, sendingSince = :now",
                          ConditionExpression=_SENDABLE,
                          ExpressionAttributeValues={":g": generation, ":rendered": "rendered", ":from": "pending",
                                                     ":to": "sending", ":now": now})
        return True
    except table.meta.client.exceptions.ConditionalCheckFailedException:
        return False


def _finish(table, key, generation, from_status, to_status, now, *, reason=None):
    sets, values = ["notifyStatus = :to"], {":g": generation, ":rendered": "rendered", ":from": from_status,
                                            ":to": to_status}
    if to_status == "sent":
        sets.append("sentAt = :now")
        values[":now"] = now
    if reason:
        sets.append("notifyReason = :reason")
        values[":reason"] = reason
    try:
        table.update_item(Key=key, UpdateExpression="SET " + ", ".join(sets), ConditionExpression=_SENDABLE,
                          ExpressionAttributeValues=values)
    except table.meta.client.exceptions.ConditionalCheckFailedException:
        pass  # the match moved on (a newer generation); the email outcome stands


def _ses_reason(err, recipient):
    """A short reason, never the address itself (SES messages name the unverified identities)."""
    code = err.response.get("Error", {}).get("Code", "Unknown")
    message = err.response.get("Error", {}).get("Message", "").lower()
    if "not verified" in message:
        return "recipient_not_verified" if recipient.lower() in message else "sender_not_verified"
    return f"ses_{code}"
