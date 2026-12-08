"""OPS-T17 criteria 2 and 3 (SYS-TC-14): scan the Lambdas' CloudWatch logs for things that must never be logged.

For each `/aws/lambda/froop-<env>-*` log group, read every event in a time window and count:
- the canaries from `froop_logging.testing` (a smoke run's synthetic resume and posting phrases,
  its address and token), and
- anything shaped like an email address or a JWT (`eyJ...`), whatever the run.

It prints only log group names and counts, never the text it matched (criterion 3), and exits 1 if
anything was found. Read-only: it needs `logs:DescribeLogGroups` and `logs:FilterLogEvents`.

    python scripts/log_privacy_scan.py --hours 24
    python scripts/log_privacy_scan.py --start 1796760000 --end 1796763600   # a smoke run's window
"""
import argparse
import re
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "libs" / "froop_logging"))
from testing import MARKERS  # noqa: E402  (froop_logging.testing, without importing the package)

PATTERNS = {
    **{name: re.compile(re.escape(marker), re.IGNORECASE) for name, marker in MARKERS.items()},
    "email_shaped": re.compile(r"[A-Za-z0-9._%+'-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}"),
    "jwt_shaped": re.compile(r"\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}"),
}


def log_groups(logs, prefix):
    names = []
    for page in logs.get_paginator("describe_log_groups").paginate(logGroupNamePrefix=prefix):
        names += [group["logGroupName"] for group in page["logGroups"]]
    return sorted(names)


def scan(logs, *, prefix, start_ms, end_ms):
    """{log group: {pattern name: events matching it}}, plus each group's event count under `events`."""
    found = {}
    for group in log_groups(logs, prefix):
        counts = dict.fromkeys(PATTERNS, 0)
        counts["events"] = 0
        pages = logs.get_paginator("filter_log_events").paginate(
            logGroupName=group, startTime=start_ms, endTime=end_ms)
        for page in pages:
            for event in page["events"]:
                counts["events"] += 1
                for name, pattern in PATTERNS.items():
                    if pattern.search(event.get("message", "")):
                        counts[name] += 1
        found[group] = counts
    return found


def report(found):
    """Lines holding only group names and counts. Returns (lines, total hits)."""
    lines, total = [], 0
    for group, counts in found.items():
        hits = {name: n for name, n in counts.items() if name != "events" and n}
        total += sum(hits.values())
        detail = ", ".join(f"{name}={n}" for name, n in sorted(hits.items())) or "clean"
        lines.append(f"{group}: {counts['events']} events, {detail}")
    lines.append(f"{len(found)} log group(s), {total} hit(s)")
    return lines, total


def main(argv=None, logs=None, clock=time.time):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--env", default="dev")
    parser.add_argument("--hours", type=float, default=24)
    parser.add_argument("--start", type=int, help="window start, epoch seconds")
    parser.add_argument("--end", type=int, help="window end, epoch seconds")
    args = parser.parse_args(argv)
    end = args.end if args.end is not None else int(clock())
    start = args.start if args.start is not None else int(end - args.hours * 3600)
    if logs is None:
        import boto3
        logs = boto3.client("logs", region_name="us-east-1")
    lines, total = report(scan(logs, prefix=f"/aws/lambda/froop-{args.env}-", start_ms=start * 1000,
                               end_ms=end * 1000))
    print("\n".join(lines))
    return 1 if total else 0


if __name__ == "__main__":
    sys.exit(main())
