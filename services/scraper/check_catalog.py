"""Resumable, local verification of the Greenhouse candidate catalog."""

import argparse
from collections import Counter
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from contextlib import contextmanager
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import sys
import tempfile
import time

# Windows' isolated/embeddable runtime omits the script directory from sys.path.
if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent))

from greenhouse import GreenhouseClient, PollError, board_token


HERE = Path(__file__).resolve().parent
RESULT_FIELDS = {"status", "checkedAt", "jobCount", "httpStatus", "reason"}


def atomic_json(path, value):
    """Replace a snapshot without leaving half-written JSON on interruption."""
    fd, name = tempfile.mkstemp(dir=path.parent, prefix=path.name, suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            json.dump(value, stream, indent=2, ensure_ascii=False)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(name, path)
    finally:
        if os.path.exists(name):
            os.unlink(name)


@contextmanager
def exclusive_run(path):
    # OS locks are released even after a crash; the harmless lock file remains.
    with path.open("a+b") as stream:
        stream.seek(0, os.SEEK_END)
        if stream.tell() == 0:
            stream.write(b"0")
            stream.flush()
        stream.seek(0)
        try:
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            raise ValueError("Another checker is already using this catalog") from exc
        try:
            yield
        finally:
            stream.seek(0)
            if os.name == "nt":
                msvcrt.locking(stream.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                fcntl.flock(stream, fcntl.LOCK_UN)


def replay_journal(path, checks):
    """Replay saved results; discard only an incomplete final write after a crash."""
    if not path.exists():
        return
    with path.open("r+b") as stream:
        while True:
            start = stream.tell()
            line = stream.readline()
            if not line:
                break
            if not line.endswith(b"\n"):
                stream.seek(start)
                stream.truncate()
                break
            row = json.loads(line)
            checks[row["boardToken"]] = row


def apply_results(catalog, checks):
    for board in catalog["boards"]:
        result = checks.get(board["boardToken"])
        if result:
            # A later failure must not retain a stale success count or HTTP code.
            for field in RESULT_FIELDS:
                board.pop(field, None)
            board.update({k: v for k, v in result.items() if k in RESULT_FIELDS})


def snapshot(folder, catalog, checks):
    apply_results(catalog, checks)
    atomic_json(folder / "catalog-checks.json", sorted(checks.values(), key=lambda r: r["boardToken"]))
    atomic_json(folder / "catalog.json", catalog)
    counts = Counter(b.get("status", "unverified") for b in catalog["boards"])
    lines = ["# Greenhouse company catalog", "",
             "Source: [companies.csv](data/companies.csv). Full named list: [catalog.json](catalog.json).", "",
             "This summary is refreshed by check_catalog.py. Checked timestamps and reasons are in "
             "[catalog-checks.json](catalog-checks.json). Verification is a snapshot, not a guarantee of future availability.", "",
             "| Status | Boards |", "|---|---:|"]
    lines.extend(f"| {status} | {count:,} |" for status, count in sorted(counts.items()))
    lines += ["", "verified = nonempty jobs passed the adapter; empty = successful empty board; "
              "unverified = not checked live. Other statuses record failures, not proof a company has no jobs.", "",
              "The checker fetches descriptions with the existing 5 MiB limit. It does not store job descriptions, "
              "subscribe users, or deploy scheduled polling.", "",
              "## Boards that passed the adapter", "",
              "| Company | Token | API endpoint | Jobs at check |", "|---|---|---|---:|"]
    for row in catalog["boards"]:
        if row.get("status") == "verified":
            name = row.get("name", row["boardToken"]).replace("|", "/").replace("\n", " ")
            lines.append(f"| {name} | {row['boardToken']} | [Jobs API]({row['apiUrl']}) | {row['jobCount']} |")
    (folder / "catalog.md").write_text("\n".join(lines) + "\n", encoding="utf-8")


def check_board(token):
    result = {"boardToken": token,
              "apiUrl": f"https://boards-api.greenhouse.io/v1/boards/{token}/jobs?content=true",
              "checkedAt": datetime.now(timezone.utc).isoformat()}
    try:
        jobs = GreenhouseClient().fetch(token)
        result.update(status="verified" if jobs else "empty", jobCount=len(jobs), httpStatus=200)
    except (PollError, ValueError) as exc:
        result.update(status="check_failed", reason=str(exc))
    return result


def select_boards(catalog, mode):
    boards = catalog["boards"]
    if mode == "all":
        return boards
    if mode == "failed":
        return [b for b in boards if b.get("status", "unverified") not in {"verified", "empty", "unverified"}]
    return [b for b in boards if b.get("status", "unverified") == "unverified"]


def run(folder, *, workers=3, limit=None, mode="unverified", interval=0.5,
        checker=check_board):
    folder = Path(folder)
    with exclusive_run(folder / ".catalog-check.lock"):
        catalog = json.loads((folder / "catalog.json").read_text(encoding="utf-8"))
        tokens = [b["boardToken"] for b in catalog["boards"]]
        if len(tokens) != len(set(tokens)) or any(board_token(t) != t for t in tokens):
            raise ValueError("Catalog contains duplicate or invalid tokens")
        path = folder / "catalog-checks.json"
        checks = {r["boardToken"]: r for r in json.loads(path.read_text(encoding="utf-8"))} if path.exists() else {}
        journal_path = folder / "catalog-progress.jsonl"
        replay_journal(journal_path, checks)
        apply_results(catalog, checks)
        selected = select_boards(catalog, mode)
        if limit is not None:
            selected = selected[:limit]
        print(f"Checking {len(selected):,} boards; {workers} workers; mode={mode}", flush=True)
        iterator = iter(selected)
        pending = {}
        completed = 0
        interrupted = False
        next_start = 0.0
        pool = ThreadPoolExecutor(max_workers=workers)
        try:
            with journal_path.open("ab") as journal:
                while True:
                    while len(pending) < workers:
                        board = next(iterator, None)
                        if board is None:
                            break
                        time.sleep(max(0, next_start - time.monotonic()))
                        future = pool.submit(checker, board["boardToken"])
                        pending[future] = board["boardToken"]
                        next_start = time.monotonic() + interval
                    if not pending:
                        break
                    done, _ = wait(pending, timeout=0.25, return_when=FIRST_COMPLETED)
                    for future in done:
                        token = pending.pop(future)
                        result = future.result()  # Unexpected bugs abort visibly, not as a provider failure.
                        if result.get("boardToken") != token:
                            raise ValueError("Checker returned a mismatched token")
                        journal.write((json.dumps(result) + "\n").encode("utf-8"))
                        journal.flush()
                        os.fsync(journal.fileno())
                        checks[token] = result
                        completed += 1
                        detail = result.get("reason", f"{result.get('jobCount', 0)} jobs")
                        print(f"[{completed}/{len(selected)}] {token}: {result['status']} ({detail})", flush=True)
                        if completed % 25 == 0:
                            snapshot(folder, catalog, checks)
        except KeyboardInterrupt:
            interrupted = True
            print("Stopping; saved results are safe. In-flight checks may finish before exit.", flush=True)
        finally:
            pool.shutdown(wait=True, cancel_futures=True)
            snapshot(folder, catalog, checks)
        print(f"Saved {completed} results. Re-run the default command to check remaining unverified boards.", flush=True)
        return 130 if interrupted else 0


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workers", type=int, default=3, choices=range(1, 6), metavar="1..5")
    parser.add_argument("--limit", type=int, help="Check at most this many eligible boards")
    parser.add_argument("--mode", choices=["unverified", "failed", "all"], default="unverified")
    args = parser.parse_args()
    if args.limit is not None and args.limit < 1:
        parser.error("--limit must be positive")
    try:
        return run(HERE, workers=args.workers, limit=args.limit, mode=args.mode)
    except (OSError, ValueError, KeyError, TypeError) as exc:
        print(f"Batch check failed: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
