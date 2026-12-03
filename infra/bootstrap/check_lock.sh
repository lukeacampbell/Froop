#!/bin/sh
# OPS-T02 criterion 5: two applies at once can't corrupt the state.
# Starts two plans against the same state at the same time; with use_lockfile one
# must wait or fail on the lock. Needs AWS credentials, so it's run by hand once
# bootstrap exists (README.md), never in unit tests.
#   sh infra/bootstrap/check_lock.sh infra/envs/dev
set -eu
dir="${1:?usage: check_lock.sh <terraform folder>}"
out=$(mktemp -d)
terraform -chdir="$dir" plan -input=false -lock-timeout=0s -out="$out/a.plan" >"$out/a.log" 2>&1 & a=$!
terraform -chdir="$dir" plan -input=false -lock-timeout=0s -out="$out/b.plan" >"$out/b.log" 2>&1 & b=$!
set +e  # one plan is expected to fail on the lock
wait $a; ra=$?
wait $b; rb=$?
set -e
if { [ "$ra" -eq 0 ] || [ "$rb" -eq 0 ]; } && grep -q "Error acquiring the state lock" "$out/a.log" "$out/b.log"; then
  echo "OK: the second run failed on the state lock (exit codes $ra and $rb)."
  exit 0
fi
echo "FAILED: expected one plan to succeed and the other to fail on the lock (exit codes $ra and $rb). Logs: $out"
exit 1
