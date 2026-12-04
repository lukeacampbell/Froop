"""Froop's shared DynamoDB key builders (DB-T02). Import keys from here; never format them by hand."""
from .items import ITEM_TYPES, MAX_ITEM_BYTES, check_item, item_size
from .keys import *  # noqa: F401,F403
from .keys import JOBICY_SOURCE_ID, discovery_checkpoint, jobicy_posting_key, posting

# Names the merged Jobicy worker (JDM-T12) already imports.
SOURCE_ID = JOBICY_SOURCE_ID


def jobicy_posting(job_id):
    """`POSTING#jobicy.{id}` / `META` (JDM-T12)."""
    return posting(jobicy_posting_key(job_id))


LEGACY_PENDING_PARTITION = f"DISCOVERY#{JOBICY_SOURCE_ID}#PENDING"


def pending_discovery(posting_key):
    """Legacy revision 1 sparse-index keys for outstanding pre-migration work."""
    return {"GSI1PK": LEGACY_PENDING_PARTITION, "GSI1SK": f"POSTING#{posting_key}"}
