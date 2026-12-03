"""Froop's shared DynamoDB key builders (DB-T02). Import keys from here; never format them by hand."""
from .items import ITEM_TYPES, MAX_ITEM_BYTES, check_item, item_size
from .keys import *  # noqa: F401,F403
from .keys import JOBICY_SOURCE_ID, discovery_checkpoint, jobicy_posting_key, posting

# Names the merged Jobicy worker (JDM-T12) already imports.
SOURCE_ID = JOBICY_SOURCE_ID


def jobicy_posting(job_id):
    """`POSTING#jobicy.{id}` / `META` (JDM-T12)."""
    return posting(jobicy_posting_key(job_id))


def pending_discovery(posting_key):
    """Revision 1's sparse GSI1 pending marker, still used by services/scraper.

    Revision 2 replaces it with `pending_discovery_item` (a separate
    `PENDING#` item). JDM-T13 moves the worker over, then this is removed.
    """
    return {"GSI1PK": f"DISCOVERY#{JOBICY_SOURCE_ID}#PENDING", "GSI1SK": f"POSTING#{posting_key}"}
