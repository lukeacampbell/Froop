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


# WEB-007: a dashboard link works for 15 minutes. Settable, like every limit (OPS-I01).
DEFAULT_LINK_TTL_SECONDS = "900"


@lru_cache(maxsize=1)
def get_match_store():
    import boto3

    from .matches import MatchStore
    from .signing import ResumeLinkSigner

    signer = ResumeLinkSigner(
        boto3.client("secretsmanager"),
        os.environ["SIGNING_KEY_SECRET_ARN"],
        os.environ["CLOUDFRONT_KEY_PAIR_ID"],
        os.environ["RESUME_BASE_URL"],
        os.environ.get("RESUME_LINK_TTL_SECONDS", DEFAULT_LINK_TTL_SECONDS),
    )
    return MatchStore(
        boto3.resource("dynamodb").Table(os.environ["TABLE_NAME"]),
        boto3.client("s3"),
        os.environ["RESUMES_BUCKET"],
        signer,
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


@lru_cache(maxsize=1)
def get_source_store():
    import boto3

    from .sources import SourceStore

    return SourceStore(boto3.resource("dynamodb").Table(os.environ["TABLE_NAME"]))
