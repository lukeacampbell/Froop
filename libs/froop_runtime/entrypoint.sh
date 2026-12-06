#!/bin/sh
# OPS-T05 criterion 3: fail at start-up, with a clear message, when a required variable is
# missing, then hand over to the Lambda runtime with the image's own CMD (its handler entry point).
set -e
cd "${LAMBDA_TASK_ROOT:-/var/task}"
python -m froop_runtime
exec /lambda-entrypoint.sh "$@"
