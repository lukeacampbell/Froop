"""Remove tests, fixtures, and docs from the shared packages copied into the base image.

The Lambda Python image has no `find`, so the base image's Dockerfile runs this instead:
    python /tmp/prune.py /var/task
"""
import shutil
import sys
from pathlib import Path

PACKAGES = ("froop_keys", "froop_budget", "experience_bank")
PATTERNS = ("test_*.py", "conftest.py", "*.md")
DIRECTORIES = ("experience_bank/samples", "experience_bank/contracts")


def prune(root):
    root = Path(root)
    for package in PACKAGES:
        for pattern in PATTERNS:
            for path in (root / package).rglob(pattern):
                path.unlink()
    for directory in DIRECTORIES:
        shutil.rmtree(root / directory, ignore_errors=True)


if __name__ == "__main__":
    prune(sys.argv[1])
