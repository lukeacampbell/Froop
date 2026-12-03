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
