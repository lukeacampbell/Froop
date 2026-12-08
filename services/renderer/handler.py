"""DEL-T04: the Renderer Lambda. One JDM-I03 render request in, one fitted PDF out.

For each SQS message:
1. Check `schemaVersion` (an unknown version fails, so SQS retries it into the DLQ).
2. Drop repeats and stale work (DEL-017): an older generation than the match's, or
   a request this match already finished.
3. Skip with `bank_replaced` if the upload isn't current or an item is missing (DEL-003).
4. Fit and render (DEL-T03), store the PDF under its generation (DEL-009), then
   update the match with writes conditional on `generation` (DB-I03) and on this
   request not having finished already: the first finishing write wins.
5. For an instant-mode new match, invoke the Notifier asynchronously (DEL-021), only
   from the delivery whose `rendered` write won.
Logs carry sub, postingKey, and generation only: never resume text (OPS-I04). Logs and the
PdfsRendered metric go through the shared helper, libs/froop_logging (OPS-T08, OPS-Q15).
"""
import json
import os

import boto3

import froop_keys
from experience_bank import ExperienceBank
from froop_logging import Logger, emit_metric

SERVICE = "renderer"

SCHEMA_VERSION = 1
FINISHED = ("rendered", "skipped", "failed")


class UnsupportedMessage(Exception):
    """A message this Renderer can't read. It's never acknowledged, so it ends in the DLQ."""


def pdf_key(sub, posting_key, generation):
    """DEL-009: one file per generation, never overwritten."""
    froop_keys.match(sub, posting_key)  # validates both before they go into an S3 key
    return f"resume/{sub}/{posting_key}/g{int(generation)}.pdf"


def process_message(message, *, bank, table, s3, resumes_bucket, notifier, notifier_function, render_fn, log=None,
                    metric=emit_metric):
    """Handle one render request. Returns the outcome; raises UnsupportedMessage or on retryable errors.

    `log` is a froop_logging Logger; `metric(name, value)` emits OPS-T08's PdfsRendered."""
    _validate(message)
    sub, posting_key = message["sub"], message["postingKey"]
    generation, request_id = int(message["generation"]), message["requestId"]
    log = (log or Logger(SERVICE)).bind(sub=sub, postingKey=posting_key, generation=generation)

    def done(outcome, **extra):
        log.info(outcome, outcome=outcome, **extra)
        return outcome

    match = table.get_item(Key=froop_keys.match(sub, posting_key), ConsistentRead=True).get("Item")
    if match is None:
        raise RuntimeError("The match doesn't exist yet")  # retried: the Matcher writes it first
    current = int(match.get("generation", 0))
    if generation < current:
        return done("dropped_stale")
    if generation == current and match.get("requestId") == request_id and match.get("renderStatus") in FINISHED:
        return done("dropped_repeat")

    def finish(status, **fields):
        """The terminal write. Returns None if it won, or the outcome to report if another delivery got there first."""
        if _update(table, sub, posting_key, generation, request_id, status, **fields):
            return None
        latest = table.get_item(Key=froop_keys.match(sub, posting_key), ConsistentRead=True).get("Item") or {}
        return "dropped_stale" if int(latest.get("generation", 0)) != generation else "dropped_repeat"

    if bank.current_doc_id(sub) != message["docId"] or bank.get_items(sub, _ranked_ids(message))["missing"]:
        return done(finish("skipped", reason="bank_replaced") or "skipped", reason="bank_replaced")
    resume_bank = bank.get_bank(sub)
    if resume_bank["docId"] != message["docId"]:  # replaced between the check and the read
        return done(finish("skipped", reason="bank_replaced") or "skipped", reason="bank_replaced")

    try:
        pdf = render_fn(resume_bank, message)
    except Exception as err:  # a resume that can't compile or fit won't on a retry either
        reason = getattr(err, "reason", None) or type(err).__name__
        return done(finish("failed", reason=reason) or "failed", reason=reason)

    key = pdf_key(sub, posting_key, generation)
    _create_once(s3, resumes_bucket, key, pdf)
    new_match = message["reason"] == "new_match"
    lost = finish("rendered", pdf_key=key, new_match=new_match)
    if lost:  # another delivery finished this request first, and only it notifies
        return done(lost)

    if new_match and match.get("deliveryMode") == "instant":
        try:
            notifier.invoke(FunctionName=notifier_function, InvocationType="Event", Payload=json.dumps(
                {"schemaVersion": 1, "mode": "instant", "sub": sub, "postingKey": posting_key,
                 "generation": generation}).encode())
        except Exception as err:  # DEL-021: logged, and the render still counts
            log.warning("notifier_invoke_failed", outcome="notifier_invoke_failed", errorType=type(err).__name__)
    metric("PdfsRendered", 1)  # only the delivery whose `rendered` write won counts the PDF
    return done("rendered", pdfKey=key)


def lambda_handler(event, context):
    """SQS batch handler. A failed record is reported back, so SQS retries it and then sends it to the DLQ."""
    dependencies = _from_env()
    log = Logger(SERVICE).for_request(context)
    failures = []
    for record in event.get("Records", []):
        try:
            process_message(json.loads(record["body"]), log=log, **dependencies)
        except Exception as err:
            # The error type only: an exception's text could repeat what the message held.
            log.error("error", outcome="error", errorType=type(err).__name__, messageId=record.get("messageId"))
            failures.append({"itemIdentifier": record["messageId"]})
    return {"batchItemFailures": failures}


def _from_env():
    from fit import fit_resume

    table = boto3.resource("dynamodb").Table(os.environ["TABLE_NAME"])
    return {"bank": ExperienceBank(table, None, None), "table": table, "s3": boto3.client("s3"),
            "resumes_bucket": os.environ["RESUMES_BUCKET"], "notifier": boto3.client("lambda"),
            "notifier_function": os.environ["NOTIFIER_FUNCTION_NAME"],
            "render_fn": lambda bank, message: fit_resume(bank, message).pdf}


def _validate(message):
    if not isinstance(message, dict) or message.get("schemaVersion") != SCHEMA_VERSION:
        raise UnsupportedMessage(f"Unsupported schemaVersion: {message.get('schemaVersion') if isinstance(message, dict) else None!r}")
    for field in ("sub", "postingKey", "docId", "requestId", "generation", "reason"):
        if field not in message:
            raise UnsupportedMessage(f"Missing field: {field}")
    if message["reason"] not in ("new_match", "regenerate"):
        raise UnsupportedMessage(f"Unknown reason: {message['reason']!r}")


def _ranked_ids(message):
    ids = []
    for key, id_key in (("rankedExperiences", "roleId"), ("rankedProjects", "projectId")):
        for ranked in message.get(key, []):
            ids.append(ranked[id_key])
            ids += [b["bulletId"] for b in ranked.get("rankedBullets", [])]
    ids += [b["bulletId"] for b in message.get("rankedSectionBullets", [])]  # DEL-T08, optional
    for ranked in message.get("skills", []):
        ids.append(ranked["category"])
        ids += list(ranked.get("rankedSkills", []))
    return ids


def _create_once(s3, bucket, key, pdf):
    """Write the PDF only if no file has that key, in one atomic step (DEL-009).

    A check-then-write let two deliveries of one generation both see no file, and the
    second overwrote the first (Luke Campbell's PR #24 review). S3's conditional create
    refuses the second write instead. Returns False when the file already existed,
    which is a duplicate delivery and fine. While another write of the same key is still
    in progress, S3 answers ConditionalRequestConflict; that is raised, so SQS retries.
    """
    try:
        s3.put_object(Bucket=bucket, Key=key, Body=pdf, ContentType="application/pdf", IfNoneMatch="*")
    except s3.exceptions.ClientError as err:
        if err.response["Error"]["Code"] == "PreconditionFailed":
            return False
        raise
    return True


def _update(table, sub, posting_key, generation, request_id, status, *, reason=None, pdf_key=None, new_match=False):
    """Write a terminal delivery state. Returns False if the write lost.

    It's conditional on the match still being at this generation (DB-I03, DEL-017) and
    on this request not having finished already. Two deliveries of one request can both
    start while it's pending (SQS delivers at least once): the first terminal write wins,
    and a later `failed` can't replace `rendered` (Luke Campbell's PR #24 review). A newer
    request at the same generation can't exist: whoever admits a request raises the
    generation (DB-I04 amendment A), so the previous request's finished state is replaced.
    """
    names = {"#status": "renderStatus"}
    values = {":status": status, ":request": request_id, ":generation": generation,
              ":rendered": "rendered", ":skipped": "skipped", ":failed": "failed"}
    sets = ["#status = :status", "requestId = :request"]
    if reason:
        sets.append("renderReason = :reason")
        values[":reason"] = reason
    if pdf_key:
        sets += ["pdfKey = :pdf", "renderedAt = :now"]
        values[":pdf"] = pdf_key
        values[":now"] = _now()
    if new_match and status == "rendered":
        sets.append("notifyStatus = if_not_exists(notifyStatus, :pending)")
        values[":pending"] = "pending"
    try:
        table.update_item(Key=froop_keys.match(sub, posting_key), UpdateExpression="SET " + ", ".join(sets),
                          ConditionExpression="generation = :generation AND NOT (requestId = :request AND "
                                              "#status IN (:rendered, :skipped, :failed))",
                          ExpressionAttributeNames=names,
                          ExpressionAttributeValues=values)
    except table.meta.client.exceptions.ConditionalCheckFailedException:
        return False
    return True


def _now():
    from datetime import datetime, timezone
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
