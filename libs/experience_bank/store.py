"""Internal storage layout for DOC# items (DB-I02). Only this package uses it (EB-010).

Under USER#{sub}:
  DOC#CURRENT              itemType CurrentUpload   the current-upload pointer (EB-008)
  DOC#UPLOAD#{docId}       itemType Upload          one upload record (EB-019)
  DOC#ITEM#{docId}.{n}     itemType Section, Entry, Bullet, SkillCategory, Skill,
                           UnclassifiedSection, HeaderBlock
"""
import re

from boto3.dynamodb.conditions import Key

import froop_keys

ITEM_TYPES = ("Section", "Entry", "Bullet", "SkillCategory", "Skill", "UnclassifiedSection", "HeaderBlock")
_ITEM_ID = re.compile(r"(?P<doc>[A-Za-z0-9_-]{1,100})\.(?P<n>\d{1,6})")


def current_key(sub):
    return froop_keys.doc(sub, "CURRENT")


def upload_key(sub, doc_id):
    return froop_keys.doc(sub, "UPLOAD", doc_id)


def item_key(sub, item_id):
    return froop_keys.doc(sub, "ITEM", item_id)


def item_id(doc_id, n):
    return f"{doc_id}.{n:04d}"


def parse_item_id(value):
    """The docId inside an item ID, or None if the ID is malformed."""
    match = _ITEM_ID.fullmatch(value) if isinstance(value, str) else None
    return match.group("doc") if match else None


def query_all(table, **kwargs):
    """Every page of a query, with strongly consistent reads."""
    kwargs.setdefault("ConsistentRead", True)
    while True:
        page = table.query(**kwargs)
        yield from page["Items"]
        if "LastEvaluatedKey" not in page:
            return
        kwargs["ExclusiveStartKey"] = page["LastEvaluatedKey"]


def doc_items(table, sub, doc_id):
    prefix = item_key(sub, f"{doc_id}.")["SK"]
    return query_all(table, KeyConditionExpression=Key("PK").eq(froop_keys.user_pk(sub)) & Key("SK").begins_with(prefix))


def upload_records(table, sub):
    prefix = froop_keys.doc(sub, "UPLOAD", "x")["SK"][:-1]
    return query_all(table, KeyConditionExpression=Key("PK").eq(froop_keys.user_pk(sub)) & Key("SK").begins_with(prefix))


def all_item_keys(table, sub):
    """Every bank item of every upload, with its docId (for cleaning up replaced banks)."""
    prefix = froop_keys.doc(sub, "ITEM", "x")["SK"][:-1]
    return query_all(table, ProjectionExpression="PK, SK, docId",
                     KeyConditionExpression=Key("PK").eq(froop_keys.user_pk(sub)) & Key("SK").begins_with(prefix))


def all_doc_keys(table, sub):
    return query_all(table, ProjectionExpression="PK, SK",
                     KeyConditionExpression=Key("PK").eq(froop_keys.user_pk(sub)) & Key("SK").begins_with("DOC#"))


def upload_object_key(sub, doc_id):
    """The S3 key of an uploaded file (EB-I01). The parser takes the student from it."""
    froop_keys.doc(sub, "UPLOAD", doc_id)  # validates both before they go into a key
    return f"uploads/{sub}/{doc_id}.tex"


def put(table, item, **kwargs):
    """Write one DOC# item after the shared itemType and size check (DB-T02)."""
    table.put_item(Item=froop_keys.check_item(item), **kwargs)
