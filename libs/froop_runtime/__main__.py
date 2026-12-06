"""`python -m froop_runtime`: exit 1 with a clear message when required configuration is missing."""
import sys

from . import check

try:
    check()
except RuntimeError as err:
    print(err, file=sys.stderr, flush=True)
    sys.exit(1)
