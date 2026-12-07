"""WEB-T10: the API's side of regeneration (WEB-013, JDM-I05, DB-I04 amendment A).

The API creates regeneration commands and nothing after that: the Matcher owns every
later state change. Two commands:

- **Upload** (`regen-upload:{docId}`): written by `POST /uploads` with `regenerate: true`,
  before the link is returned. The dispatcher fans it out once that upload is the
  student's current bank.
- **Per match** (`regen:{requestId}:{postingKey}`): `POST /matches/{postingKey}/regenerate`.
  The request-key item, the work item, and the claim on the match are one transaction
  (DB-AP21), so a request is either fully admitted or not at all.

After a write commits, the work reference is sent to the match queue (JDM-I02). Sending
is best effort: the pending work item is the source of truth, and the dispatcher's
recovery scan finds work that was never sent (JDM-004).
Once SQS accepts it, the command is stamped `matchQueueSentAt` (DB-I04), as the Matcher
stamps its own work, so recovery can tell sent work from unsent.
"""
import json
import logging
import time
import uuid

from boto3.dynamodb.types import TypeDeserializer, TypeSerializer
from botocore.exceptions import ClientError

from froop_keys import (
    match,
    match_regeneration_work_id,
    regeneration_request,
    upload_regeneration_work_id,
    work,
)

from .errors import ApiError

log = logging.getLogger(__name__)
_serialize = TypeSerializer().serialize
_deserialize = TypeDeserializer().deserialize
ADMIT_ATTEMPTS = 3


def _encode(item):
    return {k: _serialize(v) for k, v in item.items()}


def _decode(item):
    return {k: _deserialize(v) for k, v in item.items()}


def parse_idempotency_key(value):
    """A UUID in any standard spelling, as its lower-case form. Anything else is 400."""
    if not value:
        raise ApiError(400, "invalid_request", "The Idempotency-Key header must hold a UUID.")
    try:
        return str(uuid.UUID(value.strip()))
    except ValueError:
        raise ApiError(400, "invalid_request", "The Idempotency-Key header must hold a UUID.") from None


class RegenerationStore:
    def __init__(self, client, table, *, sqs=None, queue_url=None, clock=time.time):
        self.client = client
        self.table = table
        self.sqs = sqs
        self.queue_url = queue_url
        self.clock = clock

    # --- Upload command (WEB-T10 criteria 1 and 2) --------------------------------------

    def request_upload(self, sub, doc_id):
        """Write the upload's command. A repeat for the same docId is a no-op. Any other failure raises."""
        work_id = upload_regeneration_work_id(doc_id)
        now = int(self.clock())
        item = dict(work(sub, work_id), itemType="Work", workType="upload_regenerate", workId=work_id,
                    requestId=work_id, targetDocId=doc_id, reason="regenerate", state="pending",
                    requestedAt=now, createdAt=now, attemptCount=0, leaseGeneration=0)
        try:
            self.client.put_item(TableName=self.table, Item=_encode(item),
                                 ConditionExpression="attribute_not_exists(PK)")
        except ClientError as error:
            if error.response["Error"]["Code"] != "ConditionalCheckFailedException":
                raise
            return work_id
        self._send(sub, work_id)
        return work_id

    # --- Per-match command (WEB-T10 criteria 3 to 8) ------------------------------------

    def request_match(self, sub, posting_key, request_id):
        """Admit one regeneration of the caller's match and return its requestId (DB-AP21)."""
        try:
            match(sub, posting_key)
        except ValueError:
            raise ApiError(404, "not_found", "No such match.") from None  # not a key any match can have
        for _ in range(ADMIT_ATTEMPTS):
            replay = self._replay(sub, posting_key, request_id)
            if replay:
                return replay
            current = self._get(match(sub, posting_key))
            if current is None:
                raise ApiError(404, "not_found", "No such match.")
            busy = self._busy(current)
            if busy:
                # The match may be busy with this very key: another request with it can
                # commit between the replay read above and the match read. Read the key
                # again, fresh, before refusing (JDM-I05: same key, same match, same 202).
                if self._replay(sub, posting_key, request_id):
                    return request_id
                raise busy
            if self._admit(sub, posting_key, request_id, current):
                return request_id
            # Something changed between the read and the write: look again.
        raise ApiError(409, "regeneration_in_progress", "A regeneration is already running for this match.")

    def _replay(self, sub, posting_key, request_id):
        """Criterion 5 and the second half of 6: has this key been used before?"""
        seen = self._get(regeneration_request(sub, request_id))
        if seen is None:
            return None
        if seen.get("postingKey") != posting_key:
            raise ApiError(409, "idempotency_key_reused", "This Idempotency-Key was already used for another match.")
        return request_id

    @staticmethod
    def _busy(current):
        """The 409 to give if the match can't take a regeneration now, else None."""
        if current.get("activeRegenerationRequestId"):
            return ApiError(409, "regeneration_in_progress", "A regeneration is already running for this match.")
        if current.get("renderStatus") == "pending":
            return ApiError(409, "render_in_progress", "This match's resume is still being made. Try again shortly.")
        return None

    def _admit(self, sub, posting_key, request_id, current):
        old = current.get("generation")
        # The Matcher creates every match at generation 1, so one without it counts as 1.
        generation = (int(old) if old is not None else 1) + 1
        work_id = match_regeneration_work_id(request_id, posting_key)
        now = int(self.clock())
        request_item = dict(regeneration_request(sub, request_id), itemType="RegenerationRequest",
                            postingKey=posting_key, workId=work_id, createdAt=now)
        work_item = dict(work(sub, work_id), itemType="Work", workType="per_match_regenerate", workId=work_id,
                         requestId=request_id, postingKey=posting_key, generation=generation, reason="regenerate",
                         state="pending", requestedAt=now, createdAt=now, attemptCount=0, leaseGeneration=0)
        values = {":rid": request_id, ":gen": generation, ":pending": "pending"}
        if old is None:
            generation_check = "attribute_not_exists(generation)"
        else:
            generation_check = "generation = :old"
            values[":old"] = old
        claim = {
            "TableName": self.table,
            "Key": _encode(match(sub, posting_key)),
            "UpdateExpression": ("SET activeRegenerationRequestId = :rid, generation = :gen, "
                                 "activeRegenerationGeneration = :gen"),
            "ConditionExpression": ("attribute_exists(PK) AND attribute_not_exists(activeRegenerationRequestId) "
                                    "AND (attribute_not_exists(renderStatus) OR renderStatus <> :pending) "
                                    f"AND {generation_check}"),
            "ExpressionAttributeValues": _encode(values),
        }
        try:
            self.client.transact_write_items(TransactItems=[
                {"Put": {"TableName": self.table, "Item": _encode(request_item),
                         "ConditionExpression": "attribute_not_exists(SK)"}},
                {"Put": {"TableName": self.table, "Item": _encode(work_item),
                         "ConditionExpression": "attribute_not_exists(SK)"}},
                {"Update": claim},
            ])
        except ClientError as error:
            if error.response["Error"]["Code"] != "TransactionCanceledException":
                raise
            return False  # the caller reads again and says why
        self._send(sub, work_id)
        return True

    # --- Shared -------------------------------------------------------------------------

    def _get(self, key):
        item = self.client.get_item(TableName=self.table, Key=_encode(key), ConsistentRead=True).get("Item")
        return _decode(item) if item else None

    def _send(self, sub, work_id):
        """Criterion 7: the work is already safe, so a failed send is logged, not raised."""
        if not (self.sqs and self.queue_url):
            return
        try:
            self.sqs.send_message(QueueUrl=self.queue_url,
                                  MessageBody=json.dumps({"schemaVersion": 1, "sub": sub, "workId": work_id}))
        except Exception as error:  # noqa: BLE001 - recovery picks the work up (JDM-004)
            log.warning(json.dumps({"event": "match_queue_send_failed", "workId": work_id,
                                    "errorType": type(error).__name__}))
            return
        self._stamp_sent(sub, work_id)

    def _stamp_sent(self, sub, work_id):
        """Record that SQS accepted the reference (`matchQueueSentAt`, DB-I04), so recovery
        doesn't send it again. Only a command that is still pending and unstamped is marked:
        once the Matcher has claimed it, the marker is the Matcher's. Like the send, this is
        best effort. Without the marker, recovery sends the reference once more, and the
        consumer's conditional claim makes that harmless."""
        try:
            self.client.update_item(
                TableName=self.table, Key=_encode(work(sub, work_id)),
                UpdateExpression="SET matchQueueSentAt = :now",
                # The API only publishes the initial admission. Its SQS acknowledgement
                # can arrive after a worker claimed and requeued the same command.
                ConditionExpression=("#s = :pending AND leaseGeneration = :initial "
                                     "AND attribute_not_exists(matchQueueSentAt)"),
                ExpressionAttributeNames={"#s": "state"},
                ExpressionAttributeValues=_encode({":now": int(self.clock()), ":pending": "pending", ":initial": 0}))
        except ClientError as error:
            if error.response["Error"]["Code"] == "ConditionalCheckFailedException":
                return  # already claimed, or already stamped
            log.warning(json.dumps({"event": "match_queue_stamp_failed", "workId": work_id,
                                    "errorType": type(error).__name__}))
        except Exception as error:  # noqa: BLE001 - the request has succeeded; recovery resends
            log.warning(json.dumps({"event": "match_queue_stamp_failed", "workId": work_id,
                                    "errorType": type(error).__name__}))
