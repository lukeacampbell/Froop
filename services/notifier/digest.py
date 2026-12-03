"""DEL-T06: hourly and daily digests (DEL-011, DEL-018, DEL-020, DEL-022).

Each run serves one send window: the hour (hourly) or the date of the 13:00 UTC
send (daily) at the schedule's `scheduledTime`. It reads that window's GSI2 bucket
plus the earlier ones a failed run may have left (24 hourly or 7 daily), then:
- rendered and pending: claimed `pending` -> `sending` in one transaction per
  student (all or none), listed in one email with a signed resume link, then marked
  `sent` and unmarked. At most 100 matches go in one email; the rest wait for the next;
- render still pending: moved to the next send's bucket;
- skipped or failed render, or an email already sent or failed: unmarked, not sent;
- `sending` for more than 15 minutes (a crash mid-send): `failed`, unmarked, not sent.
Every change is conditional on the mark it read, so a repeated run sends nothing twice.
Logs carry sub, postingKey, and counts only: never addresses or posting text (OPS-I04).
"""
import json
from collections import defaultdict
from datetime import datetime, timedelta, timezone

from boto3.dynamodb.conditions import Key
from botocore.exceptions import ClientError

import froop_keys
from email_content import digest_email
from signing import SigningUnavailable

LOOKBACK = {"hourly": 24, "daily": 7}
STUCK_AFTER = timedelta(minutes=15)  # DEL-018
MAX_PER_EMAIL = 100  # one DynamoDB transaction claims a whole email; the rest wait for the next send


def send_window(mode, scheduled):
    """The window a run at `scheduled` serves: the last send time at or before it."""
    scheduled = scheduled.astimezone(timezone.utc)
    if mode == "hourly":
        return scheduled.replace(minute=0, second=0, microsecond=0)
    send = scheduled.replace(hour=froop_keys.DAILY_SEND_HOUR_UTC, minute=0, second=0, microsecond=0)
    return send if scheduled >= send else send - timedelta(days=1)


def buckets(mode, scheduled):
    """This send's bucket first, then the earlier ones it may have missed (DEL-T06 criterion 2)."""
    window, step = send_window(mode, scheduled), timedelta(hours=1) if mode == "hourly" else timedelta(days=1)
    label = froop_keys.utc_hour if mode == "hourly" else froop_keys.utc_date
    return [froop_keys.digest_bucket_gsi2pk(mode, label(window - step * n)) for n in range(LOOKBACK[mode] + 1)]


def parse_time(value):
    return datetime.strptime(value, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)


def _iso(moment):
    return moment.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def run_digest(mode, scheduled, *, table, ses, sender, signer, link_days, clock, log=print):
    """Send one digest run. Returns counts by outcome."""
    counts = defaultdict(int)
    next_bucket = froop_keys.digest_bucket_gsi2pk(mode, froop_keys.next_digest_window(mode, scheduled))
    to_send = defaultdict(list)  # sub -> [match]

    for bucket in buckets(mode, scheduled):
        for keys in _query(table, bucket):
            match = table.get_item(Key={"PK": keys["PK"], "SK": keys["SK"]}, ConsistentRead=True).get("Item")
            if not match or match.get("GSI2PK") != bucket:
                continue  # the index is behind the table: already handled
            outcome = _sort(table, match, bucket, next_bucket, clock)
            counts[outcome] += 1
            if outcome == "to_send":
                to_send[match["PK"].removeprefix("USER#")].append(match)

    for sub, matches in to_send.items():
        for outcome, n in _send_student(table, ses, sender, signer, link_days, clock, sub, matches, log).items():
            counts[outcome] += n
    counts.pop("to_send", None)
    log(json.dumps({"component": "notifier", "mode": mode, "window": next(iter(buckets(mode, scheduled))),
                    "outcome": "digest_run", **dict(sorted(counts.items()))}))
    return dict(counts)


def _query(table, bucket):
    kwargs = {"IndexName": "GSI2", "KeyConditionExpression": Key("GSI2PK").eq(bucket)}
    while True:
        page = table.query(**kwargs)
        yield from page.get("Items", [])
        if "LastEvaluatedKey" not in page:
            return
        kwargs["ExclusiveStartKey"] = page["LastEvaluatedKey"]


def _sort(table, match, bucket, next_bucket, clock):
    render, notify = match.get("renderStatus"), match.get("notifyStatus")
    if notify == "sending":
        since = match.get("sendingSince")
        if since and clock() - parse_time(since) > STUCK_AFTER:
            _change(table, match, bucket, "sending", "failed", clock, reason="stuck_sending", unmark=True)
            return "stuck_failed"
        return "in_progress"  # another run is sending it now
    if render == "rendered" and notify == "pending":
        return "to_send"
    if render == "pending":
        _update(table, match, bucket, "SET GSI2PK = :next", {":next": next_bucket})
        return "moved"
    _update(table, match, bucket, "REMOVE GSI2PK, GSI2SK", {})  # skipped, failed, or already notified
    return "unmarked"


def _send_student(table, ses, sender, signer, link_days, clock, sub, matches, log):
    counts = defaultdict(int)
    context = {"component": "notifier", "sub": sub}

    def fail_all(claimed, reason):
        for match in claimed:
            _change(table, match, match["GSI2PK"], "sending", "failed", clock, reason=reason, unmark=True)
        counts["failed"] += len(claimed)
        log(json.dumps({**context, "outcome": "digest_failed", "reason": reason, "matches": len(claimed)}))

    profile = table.get_item(Key=froop_keys.profile(sub), ConsistentRead=True).get("Item") or {}
    matches = sorted(matches, key=lambda m: (m.get("createdAt", ""), m["postingKey"]))
    batch, later = matches[:MAX_PER_EMAIL], matches[MAX_PER_EMAIL:]
    counts["next_send"] += len(later)  # left pending in their bucket for the next run
    claimed = batch if _claim_all(table, batch, clock) else []
    counts["lost_claim"] += len(batch) - len(claimed)
    if not claimed:
        return counts
    if not profile.get("email"):
        fail_all(claimed, "no_email_address")
        return counts
    try:
        entries = [(m.get("postingSnapshot") or {}, signer.sign(m["pdfKey"])) for m in claimed]
    except SigningUnavailable:  # OPS-014: a missing key fails these matches visibly
        fail_all(claimed, "signing_key_unavailable")
        return counts
    raw = digest_email(entries, sender=sender, recipient=profile["email"], link_days=link_days)
    try:
        ses.send_raw_email(Source=sender, Destinations=[profile["email"]], RawMessage={"Data": raw})
    except ClientError as err:
        message = err.response.get("Error", {}).get("Message", "").lower()
        code = err.response.get("Error", {}).get("Code", "Unknown")
        reason = (("recipient_not_verified" if profile["email"].lower() in message else "sender_not_verified")
                  if "not verified" in message else f"ses_{code}")
        fail_all(claimed, reason)
        return counts
    for match in claimed:
        _change(table, match, match["GSI2PK"], "sending", "sent", clock, unmark=True)
    counts["sent"] += len(claimed)
    log(json.dumps({**context, "outcome": "digest_sent", "matches": len(claimed),
                    "postingKeys": [m["postingKey"] for m in claimed]}))
    return counts


def _claim_all(table, matches, clock):
    """Claim every match for one student's email in one transaction: all of them, or none.

    Claiming match by match let two overlapping runs of one window each claim some of a
    student's matches and send two partial digests (Luke Campbell's PR #26 review). Now
    a run that loses any one claim to another run claims nothing, and sends nothing for
    that student; the winner sends one email. A match the winner didn't see stays
    `pending` in its bucket for the next run.
    """
    # The table resource's client converts plain values to DynamoDB types itself.
    now = _iso(clock())
    try:
        table.meta.client.transact_write_items(TransactItems=[{"Update": {
            "TableName": table.name,
            "Key": {"PK": m["PK"], "SK": m["SK"]},
            "UpdateExpression": "SET notifyStatus = :to, sendingSince = :now",
            "ConditionExpression": "GSI2PK = :bucket AND notifyStatus = :from AND renderStatus = :rendered",
            "ExpressionAttributeValues": {":to": "sending", ":now": now, ":bucket": m["GSI2PK"],
                                          ":from": "pending", ":rendered": "rendered"},
        }} for m in matches])
    except ClientError as err:
        if err.response.get("Error", {}).get("Code") in ("TransactionCanceledException", "TransactionConflictException"):
            return False
        raise
    return True


def _update(table, match, bucket, expression, values, condition="GSI2PK = :bucket"):
    try:
        table.update_item(Key={"PK": match["PK"], "SK": match["SK"]}, UpdateExpression=expression,
                          ConditionExpression=condition, ExpressionAttributeValues={":bucket": bucket, **values})
        return True
    except table.meta.client.exceptions.ConditionalCheckFailedException:
        return False


def _change(table, match, bucket, from_status, to_status, clock, *, reason=None, unmark=False):
    """Move notifyStatus, only while the match still holds this mark and status (DEL-018)."""
    sets, values = ["notifyStatus = :to"], {":from": from_status, ":to": to_status}
    if to_status == "sending":
        sets.append("sendingSince = :now")
        values[":now"] = _iso(clock())
        condition = "GSI2PK = :bucket AND notifyStatus = :from AND renderStatus = :rendered"
        values[":rendered"] = "rendered"
    else:
        condition = "GSI2PK = :bucket AND notifyStatus = :from"
    if to_status == "sent":
        sets.append("sentAt = :now")
        values[":now"] = _iso(clock())
    if reason:
        sets.append("notifyReason = :reason")
        values[":reason"] = reason
    expression = "SET " + ", ".join(sets) + (" REMOVE GSI2PK, GSI2SK" if unmark else "")
    return _update(table, match, bucket, expression, values, condition)
