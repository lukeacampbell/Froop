"""Start-up check for every Lambda image (OPS-T05 criterion 3, OPS-I01).

Terraform sets each function's configuration as environment variables. Each image names the
ones its code cannot run without in `FROOP_REQUIRED_ENV` (a comma-separated list, set in the
image's Dockerfile). The image's entrypoint (`entrypoint.sh`) runs `python -m froop_runtime`
before the Lambda runtime starts, so a missing variable stops the function at start-up with
one clear message, not later, in the middle of a request with a bare `KeyError`.

This module never logs variable values, only names.
"""
import os

REQUIRED_ENV_VAR = "FROOP_REQUIRED_ENV"


def required_names(environ=None):
    """The variable names the image declared, in order, without blanks or repeats."""
    environ = os.environ if environ is None else environ
    names = []
    for part in environ.get(REQUIRED_ENV_VAR, "").split(","):
        part = part.strip()
        if part and part not in names:
            names.append(part)
    return names


def missing_names(environ=None):
    """Declared variables that are unset or empty."""
    environ = os.environ if environ is None else environ
    return [name for name in required_names(environ) if not environ.get(name, "").strip()]


def startup_message(missing):
    return ("froop: cannot start: missing required environment variable(s): " + ", ".join(missing)
            + ". Terraform sets them in the function's environment block (OPS-I01); "
            "add them there and redeploy.")


def check(environ=None):
    """Raise RuntimeError, with the message above, when a declared variable is missing."""
    missing = missing_names(environ)
    if missing:
        raise RuntimeError(startup_message(missing))
