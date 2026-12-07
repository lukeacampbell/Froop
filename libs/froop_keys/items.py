"""DB-T02: the item-type registry and the item-size check.

`check_item` is called before every write: it rejects an `itemType` that isn't
in the Item Types table of planning/architecture/database/architecture.md, and
an item over the 300 KiB application ceiling (DynamoDB's own limit is 400 KB).
"""
from decimal import Decimal

ITEM_TYPES = frozenset({
    # web-app-and-api (DB-I05, DB-I04)
    "Profile", "Settings", "Subscription",
    # job-discovery-and-matching, with delivery state on Match (DB-I03, DB-I04)
    "Match", "Source", "Posting", "DiscoveryCheckpoint", "PendingDiscovery",
    "Work", "CostCounter", "CostReservation",
    # regeneration request keys, written by the API (DB-I04 amendment A)
    "RegenerationRequest",
    # the Matcher recovery sweep's checkpoint (DB-I04 amendment D, Proposed)
    "RecoveryCheckpoint",
    # delivery (DEL-027, Proposed)
    "DigestSend",
    # experience-bank (DB-I02); written only through libs/experience_bank
    "Upload", "Section", "Entry", "Bullet", "SkillCategory", "Skill",
    "UnclassifiedSection", "HeaderBlock", "CurrentUpload",
})
MAX_ITEM_BYTES = 300 * 1024


def item_size(item):
    """Approximate DynamoDB item size in bytes. It errs on the high side."""
    return sum(len(name.encode("utf-8")) + _value_size(value) for name, value in item.items())


def _value_size(value):
    if value is None or isinstance(value, bool):
        return 1
    if isinstance(value, str):
        return len(value.encode("utf-8"))
    if isinstance(value, (bytes, bytearray)):
        return len(value)
    if isinstance(value, (int, float, Decimal)):
        return len(str(value).lstrip("-").replace(".", "")) // 2 + 2
    if isinstance(value, dict):
        return 3 + sum(len(k.encode("utf-8")) + 1 + _value_size(v) for k, v in value.items())
    if isinstance(value, (list, tuple)):
        return 3 + sum(1 + _value_size(v) for v in value)
    if isinstance(value, (set, frozenset)):
        return sum(_value_size(v) for v in value)
    raise TypeError(f"Unsupported attribute type: {type(value).__name__}")


def check_item(item):
    """Raise ValueError if the item has no registered itemType or is over 300 KiB."""
    item_type = item.get("itemType")
    if item_type not in ITEM_TYPES:
        raise ValueError(f"Unregistered itemType: {item_type!r}")
    size = item_size(item)
    if size > MAX_ITEM_BYTES:
        raise ValueError(f"{item_type} item is {size} bytes, over the {MAX_ITEM_BYTES}-byte ceiling")
    return item
