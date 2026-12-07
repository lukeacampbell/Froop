"""The experience bank package (EB-I03, EB-T01). The only code that reads or writes DOC# items (EB-010).

Clients are passed in, so every function is unit-testable with moto (root AGENTS.md).
Use `ExperienceBank.from_env()` inside a Lambda.
"""
import os
import time
import uuid
from datetime import datetime, timezone
from decimal import Decimal

import boto3

from . import store

STATUSES = ("none", "awaiting_file", "pending", "parsed", "parsed_with_unclassified", "failed", "expired")
# EB-T06: why a parsed upload kept unclassified sections (budget deferred, no price or cap, or the call failed).
UNCLASSIFIED_REASONS = ("classification_deferred", "blocked_configuration", "not_classified")
DEFAULT_PENDING_TIMEOUT_SECONDS = 600  # EB-021: a setting, default 10 minutes
DEFAULT_CLAIM_SECONDS = 120  # a parse claim lasts the parser's timeout (EB-025); a setting
UPLOAD_LINK_SECONDS = 15 * 60  # EB-018
UPLOAD_CONTENT_TYPE = "application/x-tex"  # EB-001, EB-018
MAX_UPLOAD_BYTES = 1024 * 1024  # EB-018: 1 byte to 1 MB
MAX_READ_ATTEMPTS = 5
REPLACED_ITEM_TTL_SECONDS = 24 * 60 * 60  # EB-008: the safety net on a replaced bank's items


class ExperienceBank:
    def __init__(self, table, s3, uploads_bucket, *, clock=time.time,
                 pending_timeout_seconds=DEFAULT_PENDING_TIMEOUT_SECONDS, claim_seconds=DEFAULT_CLAIM_SECONDS):
        self.table, self.s3, self.uploads_bucket = table, s3, uploads_bucket
        self.clock, self.pending_timeout, self.claim_seconds = clock, pending_timeout_seconds, claim_seconds

    @classmethod
    def from_env(cls):
        """TABLE_NAME, UPLOADS_BUCKET, and the optional UPLOAD_PENDING_TIMEOUT_SECONDS and
        UPLOAD_CLAIM_SECONDS come from Terraform (OPS-I01)."""
        table = boto3.resource("dynamodb").Table(os.environ["TABLE_NAME"])
        timeout = int(os.environ.get("UPLOAD_PENDING_TIMEOUT_SECONDS", DEFAULT_PENDING_TIMEOUT_SECONDS))
        claim = int(os.environ.get("UPLOAD_CLAIM_SECONDS", DEFAULT_CLAIM_SECONDS))
        return cls(table, boto3.client("s3"), os.environ["UPLOADS_BUCKET"], pending_timeout_seconds=timeout,
                   claim_seconds=claim)

    # --- Uploading (EB-T02) ----------------------------------------------------------------

    def create_upload(self, sub, regenerate=False):
        """Issue a docId and a presigned POST for one .tex file (EB-018, EB-019).

        Writes the upload record (`awaiting_file`, `uploadExpiresAt`, `regenerate`)
        with no TTL attribute (DB-Q10). It doesn't touch the current bank: only a
        successful parse switches the pointer (EB-008). Returns
        `{docId, url, fields, expiresAt}`, with `expiresAt` as ISO 8601 UTC.
        """
        if type(regenerate) is not bool:
            raise ValueError("regenerate must be true or false")
        doc_id = uuid.uuid4().hex
        key = store.upload_object_key(sub, doc_id)
        now = self.clock()
        store.put(self.table, {
            **store.upload_key(sub, doc_id), "itemType": "Upload", "docId": doc_id, "status": "awaiting_file",
            "uploadedAt": _iso(now, micro=True), "uploadExpiresAt": int(now) + UPLOAD_LINK_SECONDS,
            "regenerate": regenerate,
        }, ConditionExpression="attribute_not_exists(PK)")
        post = self.s3.generate_presigned_post(
            Bucket=self.uploads_bucket, Key=key,
            Fields={"Content-Type": UPLOAD_CONTENT_TYPE},
            Conditions=[{"Content-Type": UPLOAD_CONTENT_TYPE}, ["content-length-range", 1, MAX_UPLOAD_BYTES]],
            ExpiresIn=UPLOAD_LINK_SECONDS)
        return {"docId": doc_id, "url": post["url"], "fields": post["fields"],
                "expiresAt": _iso(int(now) + UPLOAD_LINK_SECONDS)}

    # --- Replacing the bank (EB-T05) -------------------------------------------------------------

    def mark_file_arrived(self, sub, doc_id, owner=None):
        """Claim an upload for parsing: `awaiting_file` becomes `pending`, held by a lease.

        Returns a claim token (a non-empty string) if this run should parse, and False if
        it should stop. Pass the token to `store_bank`, and to `release_claim` if the run
        fails. A run takes the claim when:
        - the file has just arrived (`awaiting_file`, link not expired), or
        - the upload is `pending` but its claim was released or its lease ran out, so the
          run that held it died (Luke Campbell's PR #20 review), or
        - the upload is `pending` and `owner` is the one that claimed it. The parser passes
          its Lambda request ID, which an asynchronous retry keeps, so the retry of a run
          that was killed takes its own claim back at once.
        A late file (EB-T05 criterion 6), an unknown upload, a finished one, and a duplicate
        event while another run holds a live claim all return False.

        A parsed upload also returns False, but first finishes its publication: if the run
        that parsed it died after marking it `parsed` and before switching the pointer, the
        retried event switches the pointer and cleans up (Luke Campbell's second PR #20
        review). Both steps are conditional and safe to repeat, so this changes nothing
        when the publication already finished or a later upload is current.
        """
        now = int(self.clock())
        token = owner or uuid.uuid4().hex
        values = {":pending": "pending", ":awaiting": "awaiting_file", ":now": now, ":token": token,
                  ":until": now + self.claim_seconds}
        try:
            self.table.update_item(
                Key=store.upload_key(sub, doc_id),
                UpdateExpression="SET #s = :pending, pendingSince = if_not_exists(pendingSince, :now), "
                                 "claimToken = :token, claimUntil = :until",
                ConditionExpression="(#s = :awaiting AND uploadExpiresAt >= :now) OR "
                                    "(#s = :pending AND (claimUntil < :now OR claimToken = :token))",
                ExpressionAttributeNames={"#s": "status"}, ExpressionAttributeValues=values)
        except self.table.meta.client.exceptions.ConditionalCheckFailedException:
            record = self._record(sub, doc_id)
            if record and record["status"] in ("parsed", "parsed_with_unclassified"):
                self._publish(sub, doc_id, record)
            return False
        return token

    def _publish(self, sub, doc_id, record):
        """Steps 3 and 4 of `store_bank`: the conditional pointer switch, then cleanup."""
        current = self._switch_pointer(sub, doc_id, record["uploadedAt"])
        self.clean_up_replaced(sub)
        return current

    def release_claim(self, sub, doc_id, claim):
        """Give up a claim after a failed run, so its retry can parse at once. Safe to repeat."""
        try:
            self.table.update_item(
                Key=store.upload_key(sub, doc_id), UpdateExpression="SET claimUntil = :zero",
                ConditionExpression="#s = :pending AND claimToken = :token",
                ExpressionAttributeNames={"#s": "status"},
                ExpressionAttributeValues={":zero": 0, ":pending": "pending", ":token": claim})
        except self.table.meta.client.exceptions.ConditionalCheckFailedException:
            return False
        return True

    def store_bank(self, sub, doc_id, items, *, status="parsed", header_missing=False, unclassified_reason=None,
                   claim=None):
        """Bank a parsed upload: items, then the pointer switch, then cleanup (EB-008, EB-T05).

        1. Every item is written under this upload's docId. Nothing reads them yet.
        2. The record becomes `parsed` or `parsed_with_unclassified`.
        3. One conditional write moves the pointer here, but only if there's no
           current bank or the current one was issued earlier (EB-021).
        4. The items of the uploads it replaced are given a TTL, then deleted.
        Safe to repeat: a retry after a crash picks up where it stopped.
        `unclassified_reason` (EB-T06) says why sections stayed unclassified:
        one of UNCLASSIFIED_REASONS, only with `parsed_with_unclassified`.
        With `claim` (from `mark_file_arrived`), a run whose claim another run has
        since taken over publishes nothing and returns False.
        Returns True if this upload is now the current bank.
        """
        if status not in ("parsed", "parsed_with_unclassified"):
            raise ValueError(f"Invalid parsed status: {status!r}")
        if unclassified_reason is not None and (status != "parsed_with_unclassified"
                                                or unclassified_reason not in UNCLASSIFIED_REASONS):
            raise ValueError(f"Invalid unclassified reason: {unclassified_reason!r}")
        record = self._record(sub, doc_id)
        if record is None:
            raise ValueError(f"Unknown upload: {doc_id}")
        if record["status"] == "pending":
            if claim is not None and record.get("claimToken") != claim:
                return False  # another run holds this upload now
            with self.table.batch_writer() as batch:
                for item in items:
                    batch.put_item(Item=store.froop_keys.check_item(
                        {**store.item_key(sub, item["itemId"]), "docId": doc_id, **item}))
            values = {":done": status, ":pending": "pending", ":at": int(self.clock())}
            expression = "SET #s = :done, parsedAt = :at"
            condition = "#s = :pending"
            if header_missing:
                expression += ", headerMissing = :true"
                values[":true"] = True
            if unclassified_reason:
                expression += ", reason = :reason"
                values[":reason"] = unclassified_reason
            if claim is not None:
                condition += " AND claimToken = :claim"
                values[":claim"] = claim
            try:
                self.table.update_item(
                    Key=store.upload_key(sub, doc_id), UpdateExpression=expression,
                    ConditionExpression=condition, ExpressionAttributeNames={"#s": "status"},
                    ExpressionAttributeValues=values)
            except self.table.meta.client.exceptions.ConditionalCheckFailedException:
                # Another run took the claim over, or finished first. Only a finished
                # parse goes on, and switching to it again is harmless.
                record = self._record(sub, doc_id)
                if claim is not None or record["status"] not in ("parsed", "parsed_with_unclassified"):
                    return False
        elif record["status"] not in ("parsed", "parsed_with_unclassified"):
            return False  # expired or failed uploads never become current
        return self._publish(sub, doc_id, record)

    def mark_failed(self, sub, doc_id, reason):
        """Record a failed parse. The current bank and its pointer are untouched (EB-T05 criterion 4)."""
        try:
            self.table.update_item(
                Key=store.upload_key(sub, doc_id), UpdateExpression="SET #s = :failed, reason = :reason",
                ConditionExpression="#s IN (:awaiting, :pending)", ExpressionAttributeNames={"#s": "status"},
                ExpressionAttributeValues={":failed": "failed", ":reason": reason,
                                           ":awaiting": "awaiting_file", ":pending": "pending"})
        except self.table.meta.client.exceptions.ConditionalCheckFailedException:
            return False
        return True

    def clean_up_replaced(self, sub):
        """Remove the items of every upload the current bank replaced. Safe to repeat.

        Replaced means issued earlier than the current upload, or with no upload record
        left. An upload issued later is never touched, even if it isn't current yet: it
        may be about to switch the pointer (Luke Campbell's PR #20 review). Its items go
        once a still later upload becomes current, or with `delete_bank`.
        Each item first gets a TTL, so if this stops partway, DynamoDB removes the rest (EB-008).
        """
        pointer = self.table.get_item(Key=store.current_key(sub), ConsistentRead=True).get("Item")
        # Items before records: an item is written only after its record exists, so every
        # item listed here has its record in the listing below unless it was deleted.
        items = list(store.all_item_keys(self.table, sub))
        issued = {r["docId"]: r["uploadedAt"] for r in store.upload_records(self.table, sub)}

        def replaced(doc_id):
            if pointer and doc_id == pointer["docId"]:
                return False
            if doc_id not in issued:
                return True
            return bool(pointer) and issued[doc_id] < pointer["uploadedAt"]

        stale = [item for item in items if replaced(item.get("docId"))]
        expires = int(self.clock()) + REPLACED_ITEM_TTL_SECONDS
        for item in stale:
            self.table.update_item(Key={"PK": item["PK"], "SK": item["SK"]}, UpdateExpression="SET expiresAt = :e",
                                   ExpressionAttributeValues={":e": expires})
        with self.table.batch_writer() as batch:
            for item in stale:
                batch.delete_item(Key={"PK": item["PK"], "SK": item["SK"]})
        return len(stale)

    def _record(self, sub, doc_id):
        record = self.table.get_item(Key=store.upload_key(sub, doc_id), ConsistentRead=True).get("Item")
        return _plain(record) if record else None

    def _switch_pointer(self, sub, doc_id, uploaded_at):
        try:
            self.table.put_item(
                Item={**store.current_key(sub), "itemType": "CurrentUpload", "docId": doc_id,
                      "uploadedAt": uploaded_at},
                ConditionExpression="attribute_not_exists(PK) OR uploadedAt < :mine OR docId = :doc",
                ExpressionAttributeValues={":mine": uploaded_at, ":doc": doc_id})
        except self.table.meta.client.exceptions.ConditionalCheckFailedException:
            return False
        return True

    # --- Reading ------------------------------------------------------------------------

    def current_doc_id(self, sub):
        pointer = self.table.get_item(Key=store.current_key(sub), ConsistentRead=True).get("Item")
        return pointer["docId"] if pointer else None

    def current_document_condition(self, sub, doc_id):
        """EB-I03: assert the bank is still current in a low-level DynamoDB transaction."""
        return {"TableName": self.table.name,
                "Key": {k: {"S": v} for k, v in store.current_key(sub).items()},
                "ConditionExpression": "docId = :doc",
                "ExpressionAttributeValues": {":doc": {"S": doc_id}}}

    def get_bank(self, sub):
        """The current bank: header, sections grouped by category, and unclassified sections (EB-I03).

        Only items of the upload the pointer names are returned (EB-008). The pointer
        is read again after the items: if a replacement switched it meanwhile, the read
        starts over, so a reader sees the whole old bank or the whole new one, never a
        mix (EB-T05 criterion 3). Without a current bank, `docId` is None.
        """
        for _ in range(MAX_READ_ATTEMPTS):
            doc_id = self.current_doc_id(sub)
            items = [_plain(i) for i in store.doc_items(self.table, sub, doc_id)] if doc_id else []
            if self.current_doc_id(sub) == doc_id:
                break
        else:
            raise RuntimeError("The bank kept changing while it was read")
        bank = {"docId": doc_id, "status": self.upload_status(sub, doc_id)["status"] if doc_id else "none",
                "header": None, "sections": {}, "unclassified": []}
        if doc_id:
            _assemble(bank, items)
        return bank

    def get_items(self, sub, ids):
        """{"items": {id: item}, "missing": [ids]}. Missing or malformed IDs are listed, never raised."""
        found, missing = {}, []
        for item_id in dict.fromkeys(ids):
            item = None
            if store.parse_item_id(item_id):
                item = self.table.get_item(Key=store.item_key(sub, item_id), ConsistentRead=True).get("Item")
            if item:
                found[item_id] = _public(_plain(item))
            else:
                missing.append(item_id)
        return {"items": found, "missing": missing}

    def upload_status(self, sub, doc_id=None):
        """One of STATUSES, with `reason` when failed (EB-019, EB-021) or, when known, parsed_with_unclassified.

        Without a docId: the latest-issued upload. With one: that upload, and
        `isCurrentBank`. An unknown upload reports `none`.
        """
        if doc_id is None:
            records = [_plain(r) for r in store.upload_records(self.table, sub)]
            record = max(records, key=lambda r: r["uploadedAt"], default=None)
        else:
            record = self.table.get_item(Key=store.upload_key(sub, doc_id), ConsistentRead=True).get("Item")
            record = _plain(record) if record else None
        if record is None:
            result = {"status": "none", "docId": doc_id}
        else:
            result = {"status": record["status"], "docId": record["docId"]}
            now = self.clock()
            if record["status"] == "awaiting_file" and now > record["uploadExpiresAt"]:
                result["status"] = "expired"
            elif record["status"] == "pending" and now - record.get("pendingSince", now) > self.pending_timeout:
                result.update(status="failed", reason="timeout")
            elif record["status"] == "failed":
                result["reason"] = record.get("reason", "unknown")
            elif record["status"] == "parsed_with_unclassified" and record.get("reason"):
                result["reason"] = record["reason"]  # EB-T06: why sections stayed unclassified
            if record.get("headerMissing"):
                result["headerMissing"] = True
        if doc_id is not None:
            result["isCurrentBank"] = record is not None and self.current_doc_id(sub) == doc_id
        return result

    # --- Deleting ------------------------------------------------------------------------

    def delete_bank(self, sub):
        """Delete every DOC# item and every uploaded file for this student. Safe to repeat."""
        with self.table.batch_writer() as batch:
            for key in store.all_doc_keys(self.table, sub):
                batch.delete_item(Key={"PK": key["PK"], "SK": key["SK"]})
        store.froop_keys.user_pk(sub)  # validates sub before it goes into an S3 prefix
        prefix = f"uploads/{sub}/"
        paginator = self.s3.get_paginator("list_objects_v2")
        for page in paginator.paginate(Bucket=self.uploads_bucket, Prefix=prefix):
            objects = [{"Key": o["Key"]} for o in page.get("Contents", [])]
            if objects:
                self.s3.delete_objects(Bucket=self.uploads_bucket, Delete={"Objects": objects, "Quiet": True})


# --- Shaping items for readers ------------------------------------------------------------

def _iso(epoch, micro=False):
    moment = datetime.fromtimestamp(epoch, timezone.utc)
    return moment.strftime("%Y-%m-%dT%H:%M:%S.%fZ" if micro else "%Y-%m-%dT%H:%M:%SZ")


_INTERNAL = ("PK", "SK", "GSI1PK", "GSI1SK", "GSI2PK", "GSI2SK", "GSI3PK", "GSI3SK", "expiresAt")


def _plain(value):
    """DynamoDB Decimals become ints or floats, recursively."""
    if isinstance(value, Decimal):
        return int(value) if value == value.to_integral_value() else float(value)
    if isinstance(value, dict):
        return {k: _plain(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_plain(v) for v in value]
    return value


def _public(item):
    return {k: v for k, v in item.items() if k not in _INTERNAL}


def _assemble(bank, items):
    by_type = {}
    for item in sorted(items, key=lambda i: (i.get("position", 0), i["itemId"])):
        by_type.setdefault(item["itemType"], []).append(_public(item))
    header = by_type.get("HeaderBlock")
    if header:
        bank["header"] = {k: header[0][k] for k in ("itemId", "source", "text")}

    sections = {}
    for s in by_type.get("Section", []):
        sections[s["itemId"]] = {**s, "unclassified": False, "entries": [], "bullets": [], "skillCategories": []}
    entries = {e["itemId"]: {**e, "bullets": [], "subEntries": []} for e in by_type.get("Entry", [])}
    categories = {c["itemId"]: {**c, "skills": []} for c in by_type.get("SkillCategory", [])}

    for entry in entries.values():
        parent = entries.get(entry.get("parentEntryId"))
        (parent["subEntries"] if parent else sections[entry["sectionId"]]["entries"]).append(entry)
    for bullet in by_type.get("Bullet", []):
        owner = entries.get(bullet.get("entryId"))
        (owner["bullets"] if owner else sections[bullet["sectionId"]]["bullets"]).append(bullet)
    for category in categories.values():
        sections[category["sectionId"]]["skillCategories"].append(category)
    for skill in by_type.get("Skill", []):
        categories[skill["skillCategoryId"]]["skills"].append(skill)

    for section in sections.values():
        bank["sections"].setdefault(section["category"], []).append(section)
    bank["unclassified"] = [{**u, "unclassified": True} for u in by_type.get("UnclassifiedSection", [])]
