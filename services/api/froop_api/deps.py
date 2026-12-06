"""WEB-T05: where handlers get their AWS-backed stores.

Nothing here runs at import time. A store is built from environment variables the
first time a request needs it (OPS-I01), and tests replace it with
`app.dependency_overrides`.
"""
import os
from functools import lru_cache

from .profile import ProfileStore



@lru_cache(maxsize=1)
def get_profile_store() -> ProfileStore:
    import boto3

    return ProfileStore(
        boto3.resource("dynamodb").Table(os.environ["TABLE_NAME"]),
        boto3.client("cognito-idp"),
        os.environ["USER_POOL_ID"],
    )


@lru_cache(maxsize=1)
def get_bank():
    """The experience bank package (EB-I03), the only way the API touches the bank (EB-010)."""
    from experience_bank import ExperienceBank

    return ExperienceBank.from_env()


@lru_cache(maxsize=1)
def get_regeneration_store():
    """WEB-T10. The match queue is optional: until it's wired (MATCH_QUEUE_URL), work waits
    for the dispatcher's recovery scan instead of being sent (JDM-004)."""
    import boto3

    from .regeneration import RegenerationStore

    queue_url = os.environ.get("MATCH_QUEUE_URL")
    return RegenerationStore(
        boto3.client("dynamodb"),
        os.environ["TABLE_NAME"],
        sqs=boto3.client("sqs") if queue_url else None,
        queue_url=queue_url,
    )
