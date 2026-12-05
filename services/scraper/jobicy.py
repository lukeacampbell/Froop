"""JDM-T11: free Jobicy feed adapter and durable LOCAL discovery checkpoint.

SQLite is a local test harness, not Froop's production database contract.
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
import http.client
import json
from pathlib import Path
import sqlite3
import sys
import time
from urllib.parse import urlencode, urlsplit

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent))
from description_text import plain_text


class FeedError(Exception):
    pass


class CursorRejected(FeedError):
    pass


def normalize_pub_date(raw):
    """Normalize Jobicy pubDate to canonical UTC YYYY-MM-DDTHH:mm:ssZ, or None if unparseable.

    Per DB-I04 amendment B revision 2: read as UTC unless an explicit offset is carried,
    then normalize to canonical UTC YYYY-MM-DDTHH:mm:ssZ.
    """
    if not isinstance(raw, str):
        return None
    text = raw.strip()
    if not text or text.isdigit():
        return None
    dt = None
    try:
        dt = datetime.fromisoformat(text)
    except ValueError:
        try:
            dt = parsedate_to_datetime(text)
        except (ValueError, TypeError, OverflowError, IndexError):
            return None
    if dt is None:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    else:
        try:
            dt = dt.astimezone(timezone.utc)
        except OverflowError:
            return None
    if not 1970 <= dt.year <= 9999:
        return None
    return dt.strftime("%Y-%m-%dT%H:%M:%SZ")


def parse_page(body: bytes):
    try:
        data = json.loads(body)
        rows = data["jobs"]
        cursor = data["nextCursor"]
        more = data["hasMore"]
        if (data.get("success") is False or not isinstance(rows, list)
                or type(data["jobCount"]) is not int or data["jobCount"] != len(rows)
                or len(rows) > 100 or type(more) is not bool
                or (cursor is not None and (not isinstance(cursor, str) or not cursor))
                or more != (cursor is not None) or (more and not rows)):
            raise ValueError()
        jobs = []
        ids = set()
        for row in rows:
            ident = row["id"]
            if type(ident) is not int or ident <= 0 or ident in ids:
                raise ValueError()
            ids.add(ident)
            for key in ("jobTitle", "companyName", "jobGeo", "url", "jobDescription"):
                if not isinstance(row[key], str) or not row[key].strip():
                    raise ValueError()
            url = urlsplit(row["url"])
            if url.scheme != "https" or url.netloc != "jobicy.com" or not url.path.startswith("/jobs/"):
                raise ValueError()
            jobs.append(dict(postingKey=f"jobicy.{ident}", provider="jobicy",
                             jobPostId=ident, title=plain_text(row["jobTitle"]),
                             company=plain_text(row["companyName"]), location=row["jobGeo"],
                             applyUrl=row["url"], description=plain_text(row["jobDescription"]),
                             publishedAt=normalize_pub_date(row.get("pubDate")), attribution="Jobicy"))
            if not jobs[-1]["title"] or not jobs[-1]["description"]:
                raise ValueError()
        return jobs, cursor
    except (ValueError, KeyError, TypeError, UnicodeError) as exc:
        raise FeedError("Invalid or incomplete Jobicy page; checkpoint unchanged") from exc


class JobicyClient:
    """Fixed host, no credentials or redirects; at most three attempts/page."""
    def __init__(self, timeout=10, max_bytes=5 * 1024 * 1024):
        self.timeout = timeout
        self.max_bytes = max_bytes
        self.next_request = 0.0

    def fetch(self, cursor=None):
        # A shared engineering feed avoids one request per company or user.
        params = {"count": 100, "industry": "engineering"}
        if cursor is not None:
            params["cursor"] = cursor
        for attempt in range(3):
            time.sleep(max(0, self.next_request - time.monotonic()))
            conn = http.client.HTTPSConnection("jobicy.com", timeout=self.timeout)
            retry_after = None
            try:
                conn.request("GET", "/api/jobs?" + urlencode(params), headers={"Accept": "application/json", "User-Agent": "Froop/0.1"})
                response = conn.getresponse()
                status = response.status
                retry_after = response.getheader("Retry-After")
                body = response.read(self.max_bytes + 1)
                if len(body) > self.max_bytes:
                    raise FeedError("Jobicy response exceeds size limit")
                if status == 200:
                    return parse_page(body)
                if status == 400 and cursor:
                    raise CursorRejected("Jobicy rejected the saved cursor")
                if status != 429 and not 500 <= status <= 599:
                    raise FeedError(f"Jobicy HTTP {status}")
            except (OSError, http.client.HTTPException):
                pass
            finally:
                conn.close()
                self.next_request = time.monotonic() + 1
            delay = 2 ** attempt
            if retry_after:
                try:
                    delay = max(delay, int(retry_after))
                except ValueError:
                    try:
                        delay = max(delay, (parsedate_to_datetime(retry_after) - datetime.now(timezone.utc)).total_seconds())
                    except (ValueError, TypeError, OverflowError):
                        pass
            # Leave long cooldowns to the next run rather than blocking a worker.
            if delay > 30 or attempt == 2:
                raise FeedError("Jobicy unavailable/rate limited; retry later")
            self.next_request = time.monotonic() + delay
        raise FeedError("Jobicy fetch failed")


class Collector:
    def __init__(self, path):
        self.db = sqlite3.connect(path, timeout=0)
        self.db.executescript("""
            CREATE TABLE IF NOT EXISTS state (
                singleton INTEGER PRIMARY KEY CHECK(singleton=1),
                baseline INTEGER NOT NULL DEFAULT 0, cursor TEXT,
                running INTEGER NOT NULL DEFAULT 0, started REAL NOT NULL DEFAULT 0);
            INSERT OR IGNORE INTO state(singleton) VALUES(1);
            CREATE TABLE IF NOT EXISTS jobs (
                id INTEGER PRIMARY KEY, payload TEXT NOT NULL, pending INTEGER NOT NULL);
            CREATE TABLE IF NOT EXISTS cursors (cursor TEXT PRIMARY KEY);
        """)

    def close(self):
        self.db.close()

    def poll(self, client, max_pages=20, now=None):
        if max_pages < 1:
            raise ValueError("max_pages must be positive")
        now = time.time() if now is None else now
        count = 0
        restarted = False
        for _ in range(max_pages):
            # A single writer owns each page including fetch; readers may inspect
            # pending jobs. Crash/validation failure rolls back the whole page.
            try:
                self.db.execute("BEGIN IMMEDIATE")
                baseline, cursor, running, started = self.db.execute(
                    "SELECT baseline,cursor,running,started FROM state").fetchone()
                if not running:
                    if started and now - started < 3600:
                        self.db.rollback()
                        return dict(status="cooldown", pages=count, baselineComplete=bool(baseline))
                    self.db.execute("DELETE FROM cursors")
                    self.db.execute("UPDATE state SET running=1,started=?", (now,))
                if running and now - started >= 23 * 3600:
                    cursor = None
                    self.db.execute("DELETE FROM cursors")
                    self.db.execute("UPDATE state SET cursor=NULL,started=?", (now,))
                try:
                    jobs, next_cursor = client.fetch(cursor)
                except CursorRejected:
                    if restarted:
                        raise
                    restarted = True
                    self.db.execute("DELETE FROM cursors")
                    self.db.execute("UPDATE state SET cursor=NULL,started=?", (now,))
                    jobs, next_cursor = client.fetch(None)
                if next_cursor is not None:
                    if next_cursor == cursor or self.db.execute("SELECT 1 FROM cursors WHERE cursor=?", (next_cursor,)).fetchone():
                        raise FeedError("Repeated pagination cursor")
                    self.db.execute("INSERT INTO cursors VALUES(?)", (next_cursor,))
                for job in jobs:
                    self.db.execute("INSERT OR IGNORE INTO jobs VALUES(?,?,?)",
                                    (job["jobPostId"], json.dumps(job), baseline))
                self.db.execute("UPDATE state SET cursor=?,running=?,baseline=?",
                                (next_cursor, int(next_cursor is not None), int(baseline or next_cursor is None)))
                self.db.commit()
                count += 1
                if next_cursor is None:
                    return dict(status="complete", pages=count, baselineComplete=True)
            except BaseException:
                self.db.rollback()
                raise
        return dict(status="checkpointed", pages=count, baselineComplete=bool(baseline))

    def pending(self):
        # Reading never acknowledges work. A future durable downstream consumer
        # must use postingKey idempotency before acknowledging delivery.
        return [json.loads(row[0]) for row in self.db.execute(
            "SELECT payload FROM jobs WHERE pending=1 ORDER BY id")]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("poll", "pending"))
    parser.add_argument("--state", type=Path, default=Path(__file__).with_name("jobicy-state.sqlite3"))
    parser.add_argument("--max-pages", type=int, default=20)
    args = parser.parse_args()
    collector = None
    try:
        collector = Collector(args.state)
        result = collector.poll(JobicyClient(), args.max_pages) if args.command == "poll" else collector.pending()
        print(json.dumps(result, ensure_ascii=True, indent=2))
        return 0
    except (FeedError, ValueError, sqlite3.Error, OSError) as exc:
        print(f"Discovery failed: {exc}", file=sys.stderr)
        return 1
    finally:
        if collector:
            collector.close()


if __name__ == "__main__":
    sys.exit(main())
