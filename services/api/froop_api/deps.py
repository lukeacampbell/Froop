"""WEB-T05: where handlers get their AWS-backed stores.

Nothing here runs at import time. A store is built from environment variables the
first time a request needs it (OPS-I01), and tests replace it with
`app.dependency_overrides`.
"""
import os
from functools import lru_cache

from .profile import ProfileStore



@lru_cache(maxsize=1)
def get_applied_store():
    import boto3

    from .applied import AppliedStore

    return AppliedStore(boto3.resource("dynamodb").Table(os.environ["TABLE_NAME"]))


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
def get_source_store():
    import boto3

    from .sources import SourceStore

    return SourceStore(boto3.resource("dynamodb").Table(os.environ["TABLE_NAME"]))
