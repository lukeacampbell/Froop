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
DEFAULT_PENDING_TIMEOUT_SECONDS = 600  # EB-021: a setting, default 10 minutes
UPLOAD_LINK_SECONDS = 15 * 60  # EB-018
UPLOAD_CONTENT_TYPE = "application/x-tex"  # EB-001, EB-018
MAX_UPLOAD_BYTES = 1024 * 1024  # EB-018: 1 byte to 1 MB


class ExperienceBank:
    def __init__(self, table, s3, uploads_bucket, *, clock=time.time,
                 pending_timeout_seconds=DEFAULT_PENDING_TIMEOUT_SECONDS):
        self.table, self.s3, self.uploads_bucket = table, s3, uploads_bucket
        self.clock, self.pending_timeout = clock, pending_timeout_seconds

    @classmethod
    def from_env(cls):
        """TABLE_NAME, UPLOADS_BUCKET, and optional UPLOAD_PENDING_TIMEOUT_SECONDS come from Terraform (OPS-I01)."""
        table = boto3.resource("dynamodb").Table(os.environ["TABLE_NAME"])
        timeout = int(os.environ.get("UPLOAD_PENDING_TIMEOUT_SECONDS", DEFAULT_PENDING_TIMEOUT_SECONDS))
        return cls(table, boto3.client("s3"), os.environ["UPLOADS_BUCKET"], pending_timeout_seconds=timeout)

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

    # --- Reading ------------------------------------------------------------------------

    def current_doc_id(self, sub):
        pointer = self.table.get_item(Key=store.current_key(sub), ConsistentRead=True).get("Item")
        return pointer["docId"] if pointer else None

    def get_bank(self, sub):
        """The current bank: header, sections grouped by category, and unclassified sections (EB-I03).

        Only items of the upload the pointer names are returned (EB-008). Without a
        current bank, `docId` is None and the rest is empty.
        """
        doc_id = self.current_doc_id(sub)
        bank = {"docId": doc_id, "status": self.upload_status(sub, doc_id)["status"] if doc_id else "none",
                "header": None, "sections": {}, "unclassified": []}
        if doc_id:
            _assemble(bank, [_plain(i) for i in store.doc_items(self.table, sub, doc_id)])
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
        """One of STATUSES, with `reason` when failed (EB-019, EB-021).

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
