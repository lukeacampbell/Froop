"""Shared test setup for services/parser.

Unit tests use no real AWS (root AGENTS.md), so no test here may read the developer's
own AWS setup. Every test runs with dummy keys, no profile, empty config and
credentials files, and no instance metadata. A local AWS login (for example an SSO
profile) can't change or break a test (Luke Campbell's PR #28 review).
"""
import os

import pytest

_REMOVED = ("AWS_PROFILE", "AWS_DEFAULT_PROFILE", "AWS_SESSION_TOKEN", "AWS_SECURITY_TOKEN")


@pytest.fixture(autouse=True)
def _no_local_aws(monkeypatch):
    for name in _REMOVED:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "testing")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "testing")
    monkeypatch.setenv("AWS_DEFAULT_REGION", "us-east-1")
    monkeypatch.setenv("AWS_CONFIG_FILE", os.devnull)
    monkeypatch.setenv("AWS_SHARED_CREDENTIALS_FILE", os.devnull)
    monkeypatch.setenv("AWS_EC2_METADATA_DISABLED", "true")
