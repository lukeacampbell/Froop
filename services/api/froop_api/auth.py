"""WEB-T01: the user is the `sub` claim API Gateway verified, and nothing else (WEB-005).

API Gateway's JWT authorizer checks the token before the Lambda runs and passes
the claims in the event. This module never reads a token and never takes a user
ID from the path, query, or body.
"""
import os

from fastapi import Request

from .errors import ApiError

DEV_AUTH_FLAG = "FROOP_DEV_AUTH"
DEV_SUB_HEADER = "x-froop-dev-sub"


def dev_auth_enabled() -> bool:
    """Test claims are allowed only on a developer's machine.

    The flag is ignored inside Lambda, so it can't be switched on in a deployed
    environment by a stray environment variable.
    """
    return os.environ.get(DEV_AUTH_FLAG) == "1" and "AWS_LAMBDA_FUNCTION_NAME" not in os.environ


def _authorizer_sub(scope) -> str | None:
    event = scope.get("aws.event")
    if not isinstance(event, dict):
        return None
    try:
        sub = event["requestContext"]["authorizer"]["jwt"]["claims"]["sub"]
    except (KeyError, TypeError):
        return None
    return sub if isinstance(sub, str) and sub.strip() else None


def require_sub(request: Request) -> str:
    """FastAPI dependency: return the caller's `sub`, or answer 401 before any handler runs."""
    sub = _authorizer_sub(request.scope)
    if sub is None and dev_auth_enabled():
        header = request.headers.get(DEV_SUB_HEADER, "").strip()
        sub = header or None
    if sub is None:
        raise ApiError(401, "unauthorized", "Sign in to use this endpoint.")
    request.state.sub = sub
    return sub
