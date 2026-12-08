"""JDM-T06: run and checkpoint a single model ranking stage under a Matcher lease."""
from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal
import hashlib
import json
import os
import time

import boto3
from botocore.config import Config
from botocore.exceptions import ClientError

from experience_bank import ExperienceBank
from froop_budget import PriceUnknown, budget_from_env
from froop_keys import JOBICY_SOURCE_ID, posting, settings, subscription, work
from froop_logging import Logger, emit_metric
from bank_ranking import VERSION, InvalidRanking, candidates, request, validated_ranking
from jobicy_postings import _decode, _encode, is_jobicy_posting_eligible, matches_user_filters
from ranking_lease import process_match_batch


@dataclass(frozen=True)
class Limits:
    model: str
    input_tokens: int
    output_tokens: int
    request_overhead_tokens: int = 1000

    def __post_init__(self):
        if not self.model or min(self.input_tokens, self.output_tokens, self.request_overhead_tokens) < 1:
            raise ValueError("A model and positive token limits are required")


class MatcherRanker:
    def __init__(self, db, table, bank, budget, bedrock, limits, *, clock=time.time, metric=emit_metric, log=None):
        self.db, self.table, self.bank = db, table, bank
        self.budget, self.bedrock, self.limits, self.clock = budget, bedrock, limits, clock
        # OPS-T08: `metric(name, value, **kw)` is froop_logging.emit_metric; `log` is a froop_logging Logger.
        self.metric, self.log = metric, log or Logger("matcher")

    @classmethod
    def from_env(cls):
        limits = Limits(os.environ["BEDROCK_MODEL_MATCHER_RANK"], int(os.environ["MATCHER_MAX_INPUT_TOKENS"]),
                        int(os.environ["MATCHER_MAX_OUTPUT_TOKENS"]),
                        int(os.environ.get("MATCHER_REQUEST_OVERHEAD_TOKENS", "1000")))
        db = boto3.client("dynamodb")
        runtime = boto3.client("bedrock-runtime", config=Config(retries={"total_max_attempts": 1}))
        return cls(db, os.environ["TABLE_NAME"], ExperienceBank.from_env(),
                   budget_from_env(db, "matcher", limits.model), runtime, limits)

    def _read(self, key):
        raw = self.db.get_item(TableName=self.table, Key=_encode(key), ConsistentRead=True).get("Item")
        return _decode(raw) if raw else {}

    def _park(self, lease, state, reason, next_attempt=None):
        # Codes only (state, reason): never posting or bank text.
        self.log.info("work_parked", sub=lease.sub, postingKey=lease.posting_key, state=state, reason=reason)
        update = lease.write_guard(self.table, clock=self.clock)
        update["UpdateExpression"] = "SET #state = :state, errorCode = :reason"
        values = {":state": state, ":reason": reason}
        if next_attempt is not None:
            update["UpdateExpression"] += ", nextAttemptAt = :next"
            values[":next"] = next_attempt
        update["UpdateExpression"] += " REMOVE leaseOwner, leaseUntil, renderPayload, docId, rankingVersion"
        if state == "pending":
            update["UpdateExpression"] += ", matchQueueSentAt"
        if state in ("pending", "deferred_budget", "waiting_bank"):
            # Bank replacement and a declined reservation are waits, not failed attempts.
            update["UpdateExpression"] += " ADD attemptCount :undo"
            values[":undo"] = -1
        update["ExpressionAttributeValues"].update(_encode(values))
        self.db.update_item(**update)

    def _checks(self, lease, doc_id):
        member = subscription(lease.sub, JOBICY_SOURCE_ID)
        return [{"ConditionCheck": self.bank.current_document_condition(lease.sub, doc_id)},
                {"ConditionCheck": {"TableName": self.table, "Key": _encode({k: member[k] for k in ("PK", "SK")}),
                                    "ConditionExpression": "attribute_exists(PK)"}},
                {"ConditionCheck": {"TableName": self.table, "Key": _encode(posting(lease.posting_key)),
                                    "ConditionExpression": "expiresAt > :now AND availability = :available",
                                    "ExpressionAttributeValues": _encode({":now": int(self.clock()), ":available": "advertised"})}}]

    def _commit(self, lease, doc_id, action):
        try:
            self.db.transact_write_items(TransactItems=[*self._checks(lease, doc_id), action])
        except ClientError as exc:
            reasons = [r.get("Code") for r in exc.response.get("CancellationReasons", [])]
            if (exc.response["Error"]["Code"] == "TransactionCanceledException" and reasons
                    and reasons[0] == "ConditionalCheckFailed"
                    and all(r in ("ConditionalCheckFailed", "None") for r in reasons)):
                self._park(lease, "pending", "bank_changed")
                return False
            raise
        return True

    def rank(self, lease):
        """Return the checkpointed payload or None after parking the work.

        A bank change parks it in pending: the batch adapter retries the reference
        so the next owner can rank the current document.
        """
        post = self._read(posting(lease.posting_key))
        if not is_jobicy_posting_eligible(post, now=self.clock(), has_pending=True):
            return self._park(lease, "failed", "posting_expired")
        prefs = self._read(settings(lease.sub))
        if not prefs or not matches_user_filters(post, prefs):
            return self._park(lease, "failed", "filtered")
        current = self.bank.get_bank(lease.sub)
        doc = current["docId"]
        if not doc:
            return self._park(lease, "waiting_bank", "missing_bank")
        saved = self._read(work(lease.sub, lease.work_id))
        created = saved.get("createdAt")
        if isinstance(created, (int, float, Decimal)) and not isinstance(created, bool):
            # Work age at ranking time (JDM-T10 criterion 3), in seconds since admission.
            self.metric("WorkAgeSeconds", max(0, int(self.clock() - created)), namespace="Froop/Matcher", unit="Seconds")
        check = lambda: self._commit(lease, doc, {"ConditionCheck": lease.write_guard(self.table, clock=self.clock)})
        if saved.get("docId") == doc and saved.get("rankingVersion") == VERSION and saved.get("renderPayload"):
            return json.loads(saved["renderPayload"]) if check() else None

        rows = candidates(current)
        args = request(self.limits.model, self.limits.output_tokens, post, rows)
        # Bedrock counts the full Converse input for the selected model, including tool configuration.
        model_input = {k: args[k] for k in ("system", "messages", "toolConfig")}
        if rows:
            if not check():
                return None
            try:
                self.budget.estimate_micro_usd(self.limits.model, 0, self.limits.output_tokens)
            except PriceUnknown:
                return self._park(lease, "blocked_configuration", "unknown_price")
            try:
                count = self.bedrock.count_tokens(modelId=self.limits.model, input={"converse": model_input})["inputTokens"]
            except ClientError as exc:
                if exc.response["Error"]["Code"] not in ("ValidationException", "AccessDeniedException"):
                    raise
                # CountTokens can be unsupported by the model or denied to the caller.
                # Include the tool schema, system prompt, messages and framing allowance in the reservation.
                count = len(json.dumps(model_input, ensure_ascii=False).encode("utf-8"))
                count += self.limits.request_overhead_tokens
            if count > self.limits.input_tokens:
                return self._park(lease, "failed", "ranking_input_too_large")
            try:
                bound = self.budget.estimate_micro_usd(self.limits.model, count, self.limits.output_tokens)
            except PriceUnknown:
                return self._park(lease, "blocked_configuration", "unknown_price")
            result = self._invoke(lease, args, rows, bound, check)
            if result is None:
                return None
        else:
            result = {"rankedExperiences": [], "rankedProjects": [], "skills": []}
        payload = dict(result, schemaVersion=1, sub=lease.sub, postingKey=lease.posting_key, docId=doc,
                       requestId=lease.request_id, generation=lease.generation, reason="new_match")
        encoded = json.dumps(payload, separators=(",", ":"), ensure_ascii=False)
        if len(encoded.encode("utf-8")) > 200 * 1024:
            return self._park(lease, "failed", "ranking_result_too_large")
        update = lease.write_guard(self.table, clock=self.clock)
        update.update(UpdateExpression="SET docId=:doc, rankingVersion=:version, renderPayload=:result")
        update["ExpressionAttributeValues"].update(_encode({":doc": doc, ":version": VERSION, ":result": encoded}))
        return payload if self._commit(lease, doc, {"Update": update}) else None

    def _invoke(self, lease, args, rows, bound, check):
        for attempt in range(2):
            identity = json.dumps([lease.work_id, lease.request_id, lease.generation, lease.lease_generation, attempt])
            attempt_id = "rank:" + hashlib.sha256(identity.encode()).hexdigest()
            reservation = self.budget.reserve(lease.sub, attempt_id, bound,
                                              datetime.fromtimestamp(self.clock(), timezone.utc))
            status = reservation["status"]
            if status == "deferred":
                return self._park(lease, "deferred_budget", "spend_cap", reservation["nextAttemptAt"])
            if status == "blocked_configuration":
                return self._park(lease, status, "reservation_blocked")
            if status != "reserved":
                raise RuntimeError("Reservation did not authorize this ranking attempt")
            if not check():
                return None
            reply = self.bedrock.converse(**args)
            try:
                return validated_ranking(reply, rows)
            except InvalidRanking:
                self.metric("InvalidRankingOutput", 1)  # OPS-T08: every rejected model output
                self.log.warning("invalid_ranking_output", sub=lease.sub, postingKey=lease.posting_key, attempt=attempt)
                continue
        return self._park(lease, "failed", "invalid_ranking")


def process_ranking_batch(ranker, event, handoff, *, lease_seconds, max_attempts):
    """The downstream handler must commit the match under the lease and current-document guard."""
    def rank_and_handoff(lease):
        payload = ranker.rank(lease)
        if payload is not None:
            handoff(lease, payload, ranker.bank.current_document_condition(lease.sub, payload["docId"]))

    return process_match_batch(ranker.db, ranker.table, event, rank_and_handoff, lease_seconds=lease_seconds,
                               max_attempts=max_attempts, clock=ranker.clock)
