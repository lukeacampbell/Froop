"""Public Greenhouse Job Board adapter (JDM-T01); no database side effects."""

from __future__ import annotations

import argparse
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
import html
from html.parser import HTMLParser
import http.client
import json
import math
import re
import sys
import time
from urllib.parse import urlsplit


API_HOST = "boards-api.greenhouse.io"
TOKEN = re.compile(r"[A-Za-z0-9_-]{1,128}", re.ASCII)


class PollError(Exception):
    """A failed poll must never be interpreted as an empty job board."""


def board_token(source: str) -> str:
    if not isinstance(source, str) or source != source.strip():
        raise ValueError("Expected a board token or HTTPS Greenhouse board URL")
    if TOKEN.fullmatch(source):
        return source
    # Reject characters URL parsers can silently strip or reinterpret.
    if any(ord(c) <= 32 for c in source) or "\\" in source:
        raise ValueError("Invalid board URL")
    parsed = urlsplit(source)
    if (parsed.scheme != "https" or parsed.netloc not in
            {"boards.greenhouse.io", "job-boards.greenhouse.io"}
            or parsed.query or parsed.fragment):
        raise ValueError("Use a Greenhouse board URL without credentials, port or query")
    token = parsed.path.removeprefix("/").removesuffix("/")
    if not TOKEN.fullmatch(token):
        raise ValueError("Expected a single board token in the URL path")
    return token


class _Text(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self.hidden: list[str] = []

    def handle_starttag(self, tag, attrs):
        if tag in {"script", "style", "template"}:
            self.hidden.append(tag)
        if not self.hidden:
            self.parts.append(" ")

    def handle_endtag(self, tag):
        if self.hidden and tag == self.hidden[-1]:
            self.hidden.pop()
        if not self.hidden:
            self.parts.append(" ")

    def handle_data(self, data):
        if not self.hidden:
            self.parts.append(data)


def plain_text(value: str) -> str:
    parser = _Text()
    # Greenhouse may entity-encode the HTML in its content field.
    parser.feed(html.unescape(value))
    parser.close()
    return " ".join("".join(parser.parts).split())


@dataclass(frozen=True)
class Job:
    job_post_id: str
    title: str
    location: str
    apply_url: str
    description: str


def _string(obj, key):
    value = obj.get(key)
    if not isinstance(value, str) or not value.strip():
        raise PollError(f"Missing or invalid job field: {key}")
    return value


def parse_jobs(body: bytes) -> tuple[Job, ...]:
    try:
        data = json.loads(body.decode("utf-8"))
        if not isinstance(data, dict) or not isinstance(data.get("jobs"), list):
            raise PollError("Invalid jobs envelope")
        jobs = data["jobs"]
        meta = data.get("meta")
        if (not isinstance(meta, dict) or type(meta.get("total")) is not int
                or meta["total"] != len(jobs)):
            raise PollError("Missing or inconsistent total: poll may be partial")
        result, seen = [], set()
        for job in jobs:
            if not isinstance(job, dict):
                raise PollError("Invalid job record")
            post_id = job.get("id")
            if type(post_id) is not int or post_id <= 0 or post_id in seen:
                raise PollError("Invalid or duplicate job post ID")
            seen.add(post_id)
            location = job.get("location")
            if not isinstance(location, dict):
                raise PollError("Missing location")
            url = _string(job, "absolute_url")
            parsed = urlsplit(url)
            if (parsed.scheme != "https" or not parsed.hostname
                    or parsed.username is not None or parsed.password is not None
                    or any(ord(c) <= 32 for c in url) or "\\" in url):
                raise PollError("Invalid HTTPS apply URL")
            description = plain_text(_string(job, "content"))
            title = plain_text(_string(job, "title"))
            place = plain_text(_string(location, "name"))
            if not all((description, title, place)):
                raise PollError("Empty normalized job field")
            result.append(Job(str(post_id), title, place, url, description))
        return tuple(result)
    except (UnicodeError, ValueError, RecursionError) as exc:
        raise PollError("Malformed job response") from exc


class GreenhouseClient:
    def __init__(self, *, timeout=10.0, max_bytes=5 * 1024 * 1024,
                 attempts=3, budget=35.0, clock=time.monotonic,
                 sleep=time.sleep):
        if (not all(math.isfinite(v) and v > 0 for v in (timeout, budget))
                or type(max_bytes) is not int or max_bytes <= 0
                or type(attempts) is not int or not 1 <= attempts <= 3):
            raise ValueError("Invalid polling limits")
        self.timeout, self.max_bytes = timeout, max_bytes
        self.attempts, self.budget = attempts, budget
        self.clock, self.sleep = clock, sleep

    def _request(self, token, deadline):
        end = min(deadline, self.clock() + self.timeout)
        connection = http.client.HTTPSConnection(
            API_HOST, timeout=max(0.001, end - self.clock()))
        try:
            connection.connect()

            def remaining():
                seconds = end - self.clock()
                if seconds <= 0:
                    raise TimeoutError("Request deadline reached")
                if connection.sock is not None:
                    connection.sock.settimeout(seconds)

            remaining()
            connection.request("GET", f"/v1/boards/{token}/jobs?content=true",
                               headers={"Accept": "application/json",
                                        "Accept-Encoding": "identity",
                                        "User-Agent": "Froop-Greenhouse/1.0"})
            remaining()
            response = connection.getresponse()
            headers = {k.lower(): v for k, v in response.getheaders()}
            if response.status != 200:
                return response.status, headers, b""
            if headers.get("content-encoding", "identity").lower() != "identity":
                raise PollError("Unexpected compressed response")
            length = headers.get("content-length")
            if length is not None:
                if not length.isdecimal():
                    raise PollError("Invalid Content-Length")
                if int(length) > self.max_bytes:
                    raise PollError("Response exceeds size limit")
            body = bytearray()
            while True:
                remaining()
                chunk = response.read1(min(65536, self.max_bytes + 1 - len(body)))
                if not chunk:
                    break
                body.extend(chunk)
                if len(body) > self.max_bytes:
                    raise PollError("Response exceeds size limit")
            if length is not None and len(body) != int(length):
                raise PollError("Truncated response")
            return response.status, headers, bytes(body)
        finally:
            connection.close()

    def fetch(self, source: str) -> tuple[Job, ...]:
        token = board_token(source)
        deadline = self.clock() + self.budget
        for attempt in range(self.attempts):
            if self.clock() >= deadline:
                raise PollError("Poll deadline reached")
            retry_after = None
            try:
                status, headers, body = self._request(token, deadline)
                if status == 200:
                    if self.clock() >= deadline:
                        raise PollError("Poll deadline reached")
                    return parse_jobs(body)
                # Reject all redirects, including same-host redirects.
                if status != 429 and not 500 <= status <= 599:
                    raise PollError(f"Greenhouse returned HTTP {status}")
                reason = f"HTTP {status}"
                retry_after = headers.get("retry-after")
            except (OSError, http.client.HTTPException) as exc:
                reason = type(exc).__name__
            if attempt + 1 == self.attempts:
                raise PollError(f"Poll failed after {self.attempts} attempts: {reason}")
            delay = float(2 ** attempt)
            if retry_after:
                try:
                    if retry_after.isdecimal():
                        requested = float(retry_after)
                    else:
                        requested = (parsedate_to_datetime(retry_after) -
                                     datetime.now(timezone.utc)).total_seconds()
                    delay = max(delay, requested)
                except (ValueError, TypeError, OverflowError):
                    pass  # Malformed header: use bounded exponential backoff.
            if delay >= deadline - self.clock():
                raise PollError("Retry-After/backoff exceeds remaining poll budget")
            self.sleep(delay)
        raise AssertionError("Unreachable")


def main():
    parser = argparse.ArgumentParser(description="Fetch one public Greenhouse board")
    parser.add_argument("board", help="Board token or HTTPS Greenhouse board URL")
    args = parser.parse_args()
    try:
        jobs = GreenhouseClient().fetch(args.board)
    except (ValueError, PollError) as exc:
        print(f"Poll failed: {exc}", file=sys.stderr)
        return 1
    print(json.dumps({"jobs": [asdict(job) for job in jobs], "total": len(jobs)}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
