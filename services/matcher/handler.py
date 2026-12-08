"""JDM-T10: Matcher Lambda entrypoint for SQS match ranking/handoff and scheduled recovery."""
from dataclasses import dataclass
import json
import os
import time
import uuid

import boto3
from botocore.config import Config
from botocore.exceptions import ClientError

from discovery_fanout import fanout_pending_page
from enrollment_backfill import backfill_subscription
from experience_bank import ExperienceBank
from froop_budget import budget_from_env
from froop_logging import Logger, emit_metric
from froop_keys import (
    JOBICY_SOURCE_ID,
    MATCHER_RECOVERY_SWEEP,
    check_item,
    recovery_checkpoint,
    subscribers_gsi1pk,
    subscription,
    user_pk,
    work,
)
from jobicy_postings import _decode, _encode, list_pending_discoveries
from match_dispatch import recover_pending_page
from rank_work import DEFAULT_RANKER, VALID_RANKERS, Limits, MatcherRanker, process_ranking_batch
from regeneration import DEFAULT_WAIT_SECONDS, make_upload_processor
from render_handoff import make_render_handoff, recover_render_pending_page

DEFAULT_LAMBDA_TIMEOUT_SECONDS = 120
DEFAULT_LEASE_SECONDS = 180
DEFAULT_MAX_ATTEMPTS = 2
# Conservative CountTokens fallback counts UTF-8 JSON bytes (~3-4x tokens) plus overhead.
DEFAULT_MAX_INPUT_TOKENS = 48_000
DEFAULT_MAX_OUTPUT_TOKENS = 4_096
DEFAULT_BEDROCK_TIMEOUT_SECONDS = 30.0
DEFAULT_RECOVERY_LEASE_SECONDS = 180
DEFAULT_RECOVERY_PAGE_SIZE = 100
DEFAULT_RECOVERY_MAX_PAGES = 10
DEFAULT_RECOVERY_RESERVE_MS = 15_000
BACKFILL_WORK_ID = f"backfill:{JOBICY_SOURCE_ID}"
_USER_PREFIX = user_pk("u")[:-1]


@dataclass(frozen=True)
class MatcherConfig:
    table_name: str
    match_queue_url: str
    render_queue_url: str
    model_id: str
    ranker: str = DEFAULT_RANKER
    lease_seconds: int = DEFAULT_LEASE_SECONDS
    max_attempts: int = DEFAULT_MAX_ATTEMPTS
    max_input_tokens: int = DEFAULT_MAX_INPUT_TOKENS
    max_output_tokens: int = DEFAULT_MAX_OUTPUT_TOKENS
    bedrock_timeout_seconds: float = DEFAULT_BEDROCK_TIMEOUT_SECONDS
    recovery_lease_seconds: int = DEFAULT_RECOVERY_LEASE_SECONDS
    recovery_page_size: int = DEFAULT_RECOVERY_PAGE_SIZE
    recovery_max_pages: int = DEFAULT_RECOVERY_MAX_PAGES
    recovery_reserve_ms: int = DEFAULT_RECOVERY_RESERVE_MS
    regen_wait_seconds: int = DEFAULT_WAIT_SECONDS

    @classmethod
    def from_env(cls, context=None):
        env = os.environ.get
        cfg = cls(
            table_name=os.environ["TABLE_NAME"],
            match_queue_url=os.environ["MATCH_QUEUE_URL"],
            render_queue_url=os.environ["RENDER_QUEUE_URL"],
            model_id=os.environ["BEDROCK_MODEL_MATCHER"],
            ranker=env("MATCHER_RANKER", DEFAULT_RANKER),
            lease_seconds=int(env("MATCHER_LEASE_SECONDS", DEFAULT_LEASE_SECONDS)),
            max_attempts=int(env("MATCHER_MAX_ATTEMPTS", DEFAULT_MAX_ATTEMPTS)),
            max_input_tokens=int(env("MATCHER_MAX_INPUT_TOKENS", DEFAULT_MAX_INPUT_TOKENS)),
            max_output_tokens=int(env("MATCHER_MAX_OUTPUT_TOKENS", DEFAULT_MAX_OUTPUT_TOKENS)),
            bedrock_timeout_seconds=float(env("MATCHER_BEDROCK_TIMEOUT_SECONDS", DEFAULT_BEDROCK_TIMEOUT_SECONDS)),
            recovery_lease_seconds=int(env("MATCHER_RECOVERY_LEASE_SECONDS", DEFAULT_RECOVERY_LEASE_SECONDS)),
            recovery_page_size=int(env("MATCHER_RECOVERY_PAGE_SIZE", DEFAULT_RECOVERY_PAGE_SIZE)),
            recovery_max_pages=int(env("MATCHER_RECOVERY_MAX_PAGES", DEFAULT_RECOVERY_MAX_PAGES)),
            recovery_reserve_ms=int(env("MATCHER_RECOVERY_RESERVE_MS", DEFAULT_RECOVERY_RESERVE_MS)),
            regen_wait_seconds=int(env("MATCHER_REGEN_WAIT_SECONDS", DEFAULT_WAIT_SECONDS)),
        )
        cfg.validate(context=context)
        return cfg

    def validate(self, context=None):
        if self.ranker not in VALID_RANKERS:
            raise ValueError(f"MATCHER_RANKER must be one of {sorted(VALID_RANKERS)}, got {self.ranker!r}")
        if self.lease_seconds < DEFAULT_LAMBDA_TIMEOUT_SECONDS + 1:
            raise ValueError("MATCHER_LEASE_SECONDS must outlast the 120s Lambda timeout")
        if not 1 <= self.max_attempts <= 10:
            raise ValueError("MATCHER_MAX_ATTEMPTS must be between 1 and 10")
        if self.max_input_tokens < 1 or self.max_output_tokens < 1:
            raise ValueError("Token limits must be positive integers")
        if not 1 <= self.bedrock_timeout_seconds <= 60:
            raise ValueError("MATCHER_BEDROCK_TIMEOUT_SECONDS must be between 1 and 60")
        if self.recovery_lease_seconds < DEFAULT_LAMBDA_TIMEOUT_SECONDS + 1:
            raise ValueError("MATCHER_RECOVERY_LEASE_SECONDS must outlast the 120s Lambda timeout")
        if not 1 <= self.recovery_page_size <= 100:
            raise ValueError("MATCHER_RECOVERY_PAGE_SIZE must be between 1 and 100")
        if self.recovery_max_pages < 1:
            raise ValueError("MATCHER_RECOVERY_MAX_PAGES must be at least 1")
        if self.recovery_reserve_ms < 15_000:
            raise ValueError("MATCHER_RECOVERY_RESERVE_MS must reserve at least 15000 ms for checkpointing")
        if not 0 <= self.regen_wait_seconds <= 900:
            raise ValueError("MATCHER_REGEN_WAIT_SECONDS must be between 0 and 900 (the SQS delay limit)")

        remaining_fn = getattr(context, "get_remaining_time_in_millis", None)
        if callable(remaining_fn):
            remaining = remaining_fn()
            if isinstance(remaining, (int, float)) and not isinstance(remaining, bool):
                if self.lease_seconds * 1000 <= remaining:
                    raise ValueError("Matcher lease must outlast Lambda timeout")
                if self.recovery_lease_seconds * 1000 <= remaining:
                    raise ValueError("Recovery lease must outlast Lambda timeout")


def _emit_emf(metrics, *, function_name, emit=print):
    """OPS-T08 metrics through the shared helper; `emit` receives each EMF line.

    FailedRecords keeps its FunctionName dimension because the Matcher's alarm reads it.
    """
    for name, (value, unit) in metrics.items():
        emit_metric(name, value, namespace="Froop/Matcher", unit=unit,
                    dimensions={"FunctionName": function_name}, out=emit)


def _log_json(emit, payload, request_id=None):
    """One froop_logging line (OPS-I04): drops sensitive names, scrubs strings, never raw text."""
    fields = dict(payload)
    message = str(fields.pop("event", None) or fields.pop("status", None) or fields.get("component", "matcher"))
    Logger("matcher", out=emit).for_request(request_id=request_id).info(message, **fields)


def _sub_of(pk):
    """The student's sub from a USER# key, or None unless the key is exactly froop_keys' own."""
    sub = pk.removeprefix(_USER_PREFIX)
    try:
        return sub if sub and user_pk(sub) == pk else None
    except ValueError:
        return None


def _remaining_ms_fn(context, default=120_000):
    fn = getattr(context, "get_remaining_time_in_millis", None)
    if callable(fn):
        return fn
    return lambda: default


def _parse_plain_cursor(cursor):
    if cursor is None:
        return None
    if (
        not isinstance(cursor, dict)
        or set(cursor) != {"PK", "SK"}
        or not isinstance(cursor["PK"], str)
        or not cursor["PK"]
        or not isinstance(cursor["SK"], str)
        or not cursor["SK"]
    ):
        raise ValueError("Malformed recovery cursor")
    return {"PK": cursor["PK"], "SK": cursor["SK"]}


def _raw_lek_to_plain(lek):
    if lek is None:
        return None
    if not isinstance(lek, dict) or set(lek) != {"PK", "SK"}:
        raise ValueError("Unexpected LastEvaluatedKey shape")
    decoded = _decode(lek)
    return _parse_plain_cursor(decoded)


def _claim_recovery_checkpoint(db, table, *, sweep, owner, now_epoch, lease_seconds):
    key = recovery_checkpoint(sweep)
    try:
        resp = db.update_item(
            TableName=table,
            Key=_encode(key),
            UpdateExpression=(
                "SET leaseOwner = :me, leaseUntil = :until, itemType = :type, updatedAt = :now, "
                "leaseGeneration = if_not_exists(leaseGeneration, :zero) + :one, "
                "sweepStartedAt = if_not_exists(sweepStartedAt, :now)"
            ),
            ConditionExpression="attribute_not_exists(PK) OR leaseUntil <= :now",
            ExpressionAttributeValues=_encode({
                ":me": owner,
                ":until": now_epoch + lease_seconds,
                ":type": "RecoveryCheckpoint",
                ":now": now_epoch,
                ":zero": 0,
                ":one": 1,
            }),
            ReturnValues="ALL_NEW",
        )
        return check_item(_decode(resp["Attributes"]))
    except ClientError as exc:
        if exc.response.get("Error", {}).get("Code") == "ConditionalCheckFailedException":
            return None
        raise


def _clear_recovery_cursor(db, table, *, sweep, owner, lease_generation, now_epoch):
    db.update_item(
        TableName=table,
        Key=_encode(recovery_checkpoint(sweep)),
        UpdateExpression="REMOVE lastEvaluatedKey SET updatedAt = :now",
        ConditionExpression="leaseOwner = :me AND leaseGeneration = :gen",
        ExpressionAttributeValues=_encode({
            ":me": owner,
            ":gen": lease_generation,
            ":now": now_epoch,
        }),
    )


def _save_recovery_page(db, table, *, sweep, owner, lease_generation, now_epoch, next_cursor):
    key = recovery_checkpoint(sweep)
    if next_cursor is None:
        update_expr = (
            "REMOVE lastEvaluatedKey, sweepStartedAt "
            "SET lastSweepCompletedAt = :now, updatedAt = :now"
        )
        values = {":now": now_epoch, ":me": owner, ":gen": lease_generation}
    else:
        update_expr = "SET lastEvaluatedKey = :lek, updatedAt = :now"
        values = {":lek": next_cursor, ":now": now_epoch, ":me": owner, ":gen": lease_generation}
    db.update_item(
        TableName=table,
        Key=_encode(key),
        UpdateExpression=update_expr,
        ConditionExpression="leaseOwner = :me AND leaseGeneration = :gen",
        ExpressionAttributeValues=_encode(values),
    )


def _release_recovery_checkpoint(db, table, *, sweep, owner, lease_generation, now_epoch):
    try:
        db.update_item(
            TableName=table,
            Key=_encode(recovery_checkpoint(sweep)),
            UpdateExpression="SET leaseUntil = :now, updatedAt = :now",
            ConditionExpression="leaseOwner = :me AND leaseGeneration = :gen",
            ExpressionAttributeValues=_encode({
                ":now": now_epoch,
                ":me": owner,
                ":gen": lease_generation,
            }),
        )
    except ClientError as exc:
        if exc.response.get("Error", {}).get("Code") != "ConditionalCheckFailedException":
            raise


def _run_enrollment_backfill(
    db,
    table,
    *,
    backfill_fn,
    remaining_ms,
    reserve_ms,
    clock,
    log,
):
    processed = 0
    query = {
        "TableName": table,
        "IndexName": "GSI1",
        "KeyConditionExpression": "GSI1PK = :pk",
        "ExpressionAttributeValues": _encode({":pk": subscribers_gsi1pk(JOBICY_SOURCE_ID)}),
        "Limit": 50,
    }
    while remaining_ms() > reserve_ms:
        page = db.query(**query)
        for raw in page.get("Items", []):
            if remaining_ms() <= reserve_ms:
                return processed
            sub_pk = raw.get("GSI1SK", {}).get("S") or raw.get("PK", {}).get("S", "")
            sub = _sub_of(sub_pk)
            if not sub:
                continue
            receipt = db.get_item(
                TableName=table,
                Key=_encode(work(sub, BACKFILL_WORK_ID)),
                ConsistentRead=True,
            ).get("Item")
            sub_key = subscription(sub, JOBICY_SOURCE_ID)
            member = db.get_item(
                TableName=table,
                Key=_encode({"PK": sub_key["PK"], "SK": sub_key["SK"]}),
                ConsistentRead=True,
            ).get("Item")
            if member is None:
                continue
            created_at = _decode(member).get("createdAt")
            if not isinstance(created_at, str) or not created_at:
                continue
            if receipt and _decode(receipt).get("subscriptionCreatedAt") == created_at:
                continue
            backfill_fn(db, table, sub, created_at, clock=clock)
            processed += 1
        last_key = page.get("LastEvaluatedKey")
        if not last_key:
            break
        query["ExclusiveStartKey"] = last_key
    if processed:
        _log_json(log, {"component": "matcher_recovery", "event": "enrollment_backfill", "subscriptions": processed})
    return processed


def _run_pending_discovery_fanout(
    db,
    table,
    sqs,
    match_queue_url,
    *,
    remaining_ms,
    reserve_ms,
    clock,
    log,
):
    fanned = 0
    pending_items = list_pending_discoveries(db, table)
    for item in pending_items:
        posting_key = item.get("postingKey")
        if not isinstance(posting_key, str) or not posting_key:
            continue
        while remaining_ms() > reserve_ms:
            status = fanout_pending_page(
                db,
                table,
                posting_key,
                clock=clock,
                log=log,
                sqs=sqs,
                queue_url=match_queue_url,
            )
            fanned += 1
            if status != "more":
                break
        if remaining_ms() <= reserve_ms:
            break
    return fanned


def run_recovery_sweep(
    db,
    table,
    sqs,
    *,
    match_queue_url,
    render_queue_url,
    current_doc_id,
    owner,
    lease_seconds=DEFAULT_RECOVERY_LEASE_SECONDS,
    page_size=DEFAULT_RECOVERY_PAGE_SIZE,
    max_pages=DEFAULT_RECOVERY_MAX_PAGES,
    reserve_ms=DEFAULT_RECOVERY_RESERVE_MS,
    remaining_ms=lambda: 120_000,
    clock=time.time,
    log=print,
    emit=print,
    function_name="matcher",
    backfill_fn=backfill_subscription,
):
    """Run one fenced RecoveryCheckpoint pass plus pending Jobicy fanout and backfill."""
    now_epoch = int(clock())
    checkpoint = _claim_recovery_checkpoint(
        db,
        table,
        sweep=MATCHER_RECOVERY_SWEEP,
        owner=owner,
        now_epoch=now_epoch,
        lease_seconds=lease_seconds,
    )
    if checkpoint is None:
        _log_json(log, {"component": "matcher_recovery", "status": "lease_held"}, request_id=owner)
        return {"status": "lease_held"}

    lease_gen = int(checkpoint["leaseGeneration"])
    sweep_started_at = checkpoint.get("sweepStartedAt", now_epoch)
    fence_lost = False
    pages = 0
    sweep_completed = False

    try:
        try:
            cursor = _parse_plain_cursor(checkpoint.get("lastEvaluatedKey"))
        except ValueError:
            _log_json(log, {"component": "matcher_recovery", "event": "invalid_recovery_cursor"}, request_id=owner)
            _clear_recovery_cursor(
                db,
                table,
                sweep=MATCHER_RECOVERY_SWEEP,
                owner=owner,
                lease_generation=lease_gen,
                now_epoch=int(clock()),
            )
            cursor = None

        while pages < max_pages and remaining_ms() > reserve_ms:
            ddb_cursor = _encode(cursor) if cursor is not None else None
            try:
                next_raw = recover_pending_page(
                    db,
                    table,
                    sqs,
                    match_queue_url,
                    cursor=ddb_cursor,
                    page_size=page_size,
                    current_doc_id=current_doc_id,
                    clock=clock,
                )
            except ClientError as exc:
                err_code = exc.response.get("Error", {}).get("Code")
                if err_code == "ValidationException" and cursor is not None:
                    _log_json(log, {"component": "matcher_recovery", "event": "invalid_recovery_cursor"}, request_id=owner)
                    _clear_recovery_cursor(
                        db,
                        table,
                        sweep=MATCHER_RECOVERY_SWEEP,
                        owner=owner,
                        lease_generation=lease_gen,
                        now_epoch=int(clock()),
                    )
                    cursor = None
                    continue
                raise

            recover_render_pending_page(
                db,
                table,
                sqs,
                render_queue_url,
                cursor=ddb_cursor,
                page_size=page_size,
                clock=clock,
                log=log,
            )
            next_cursor = _raw_lek_to_plain(next_raw)
            pages += 1
            save_epoch = int(clock())
            try:
                _save_recovery_page(
                    db,
                    table,
                    sweep=MATCHER_RECOVERY_SWEEP,
                    owner=owner,
                    lease_generation=lease_gen,
                    now_epoch=save_epoch,
                    next_cursor=next_cursor,
                )
            except ClientError as exc:
                if exc.response.get("Error", {}).get("Code") == "ConditionalCheckFailedException":
                    fence_lost = True
                    _log_json(log, {"component": "matcher_recovery", "status": "fence_lost", "pages": pages}, request_id=owner)
                    return {"status": "fence_lost", "pages": pages}
                raise
            cursor = next_cursor
            if cursor is None:
                sweep_completed = True
                break

        if remaining_ms() > reserve_ms:
            _run_pending_discovery_fanout(
                db,
                table,
                sqs,
                match_queue_url,
                remaining_ms=remaining_ms,
                reserve_ms=reserve_ms,
                clock=clock,
                log=log,
            )
        if remaining_ms() > reserve_ms:
            _run_enrollment_backfill(
                db,
                table,
                backfill_fn=backfill_fn,
                remaining_ms=remaining_ms,
                reserve_ms=reserve_ms,
                clock=clock,
                log=log,
            )

        end_epoch = int(clock())
        metrics = {"RecoveryPages": (pages, "Count")}
        if sweep_completed:
            metrics["RecoverySweepSeconds"] = (max(0, end_epoch - int(sweep_started_at)), "Seconds")
        _emit_emf(metrics, function_name=function_name, emit=emit)
        _log_json(log, {
            "component": "matcher_recovery",
            "status": "complete" if sweep_completed else "partial",
            "pages": pages,
        }, request_id=owner)
        return {"status": "complete" if sweep_completed else "partial", "pages": pages}
    finally:
        if not fence_lost:
            _release_recovery_checkpoint(
                db,
                table,
                sweep=MATCHER_RECOVERY_SWEEP,
                owner=owner,
                lease_generation=lease_gen,
                now_epoch=int(clock()),
            )


def _from_env(config):
    dynamo_cfg = Config(connect_timeout=3, read_timeout=5, retries={"mode": "standard", "total_max_attempts": 3})
    dynamo = boto3.client("dynamodb", config=dynamo_cfg)
    table_res = boto3.resource("dynamodb", config=dynamo_cfg).Table(config.table_name)
    sqs = boto3.client("sqs", config=dynamo_cfg)
    # Disable SDK retries so every Bedrock invocation receives its own JDM-I04 reservation.
    bedrock = (
        boto3.client(
            "bedrock-runtime",
            config=Config(connect_timeout=5, read_timeout=config.bedrock_timeout_seconds, retries={"total_max_attempts": 1}),
        )
        if config.ranker == "bedrock"
        else None
    )
    bank = ExperienceBank(table_res, None, None)
    budget = budget_from_env(dynamo, "matcher", config.model_id) if config.ranker == "bedrock" else None
    ranker = MatcherRanker(
        dynamo,
        config.table_name,
        bank,
        budget,
        bedrock,
        Limits(config.model_id, config.max_input_tokens, config.max_output_tokens),
        ranker_mode=config.ranker,
    )
    return {
        "dynamo": dynamo,
        "sqs": sqs,
        "bank": bank,
        "ranker": ranker,
    }


def process_event(
    event,
    context,
    *,
    config,
    dynamo,
    sqs,
    bank,
    ranker,
    clock=time.time,
    log=print,
    emit=print,
    backfill_fn=backfill_subscription,
):
    """Handle either an SQS Match queue batch or a scheduled Matcher recovery event."""
    if not isinstance(event, dict):
        raise ValueError("Unsupported Matcher event")
    function_name = getattr(context, "function_name", "matcher")

    if "Records" in event:
        created = []
        handoff = make_render_handoff(dynamo, config.table_name, sqs, config.render_queue_url, clock=clock, log=log,
                                      on_created=lambda: created.append(1))
        on_upload = make_upload_processor(dynamo, config.table_name, bank, sqs, config.match_queue_url,
                                          clock=clock, wait_seconds=config.regen_wait_seconds)
        result = process_ranking_batch(
            ranker,
            event,
            handoff,
            lease_seconds=config.lease_seconds,
            max_attempts=config.max_attempts,
            on_upload=on_upload,
        )
        records_count = len(event["Records"])
        failures = result.get("batchItemFailures", [])
        metrics = {"RecordsProcessed": (records_count, "Count")}
        if failures:
            metrics["FailedRecords"] = (len(failures), "Count")
        _emit_emf(metrics, function_name=function_name, emit=emit)
        if created:
            emit_metric("Matches", len(created), out=emit)  # OPS-T08: standard metric, no dimensions
        _log_json(log, {"component": "matcher", "records": records_count, "failures": len(failures),
                        "matches": len(created),
                        "rankerMode": getattr(ranker, "ranker_mode", config.ranker)}, request_id=getattr(context, "aws_request_id", None))
        return result

    if event != {"schemaVersion": 1, "task": "matcher_recovery"}:
        raise ValueError("Unsupported Matcher scheduled event")

    owner = getattr(context, "aws_request_id", None) or str(uuid.uuid4())
    return run_recovery_sweep(
        dynamo,
        config.table_name,
        sqs,
        match_queue_url=config.match_queue_url,
        render_queue_url=config.render_queue_url,
        current_doc_id=bank.current_doc_id,
        owner=owner,
        lease_seconds=config.recovery_lease_seconds,
        page_size=config.recovery_page_size,
        max_pages=config.recovery_max_pages,
        reserve_ms=config.recovery_reserve_ms,
        remaining_ms=_remaining_ms_fn(context),
        clock=clock,
        log=log,
        emit=emit,
        function_name=function_name,
        backfill_fn=backfill_fn,
    )


def lambda_handler(event, context):
    """Thin AWS Lambda entrypoint for Matcher SQS batches and recovery ticks."""
    config = MatcherConfig.from_env(context=context)
    deps = _from_env(config)
    return process_event(event, context, config=config, **deps)
