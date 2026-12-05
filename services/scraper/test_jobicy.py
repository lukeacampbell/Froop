import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from jobicy import Collector, CursorRejected, FeedError, JobicyClient, normalize_pub_date, parse_page


def page(ids=(1,), cursor=None):
    return json.dumps(dict(jobCount=len(ids), nextCursor=cursor, hasMore=cursor is not None,
        jobs=[dict(id=i, jobTitle="Software Engineer", companyName="Example", jobGeo="USA",
                   url=f"https://jobicy.com/jobs/{i}-engineer", pubDate="2026-11-27 12:00:00",
                   jobDescription="<p>Build APIs.</p><script>bad()</script>") for i in ids])).encode()


class FakeClient:
    def __init__(self, *pages):
        self.pages = iter(pages)
        self.calls = []

    def fetch(self, cursor):
        self.calls.append(cursor)
        result = next(self.pages)
        if isinstance(result, Exception):
            raise result
        return parse_page(result)


class CollectorTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.path = Path(self.temp.name) / "state.sqlite3"
        self.c = Collector(self.path)

    def tearDown(self):
        self.c.close()
        self.temp.cleanup()

    def test_baseline_then_new_jobs_only_and_durable_pending(self):
        self.c.poll(FakeClient(page()), now=10000)
        self.assertEqual(self.c.pending(), [])
        self.c.poll(FakeClient(page((1, 2))), now=14000)
        self.c.close()
        self.c = Collector(self.path)
        self.assertEqual([j["postingKey"] for j in self.c.pending()], ["jobicy.2"])
        self.c.poll(FakeClient(page((2, 3))), now=18000)
        self.assertEqual(len(self.c.pending()), 2)
        self.assertEqual(self.c.db.execute("SELECT count(*) FROM jobs").fetchone()[0], 3)

    def test_interrupted_baseline_resumes_without_alerting(self):
        self.c.poll(FakeClient(page(cursor="a")), max_pages=1, now=10000)
        with self.assertRaises(FeedError):
            self.c.poll(FakeClient(FeedError("network")), now=10001)
        client = FakeClient(page((2,)))
        self.c.poll(client, now=10002)
        self.assertEqual(client.calls, ["a"])
        self.assertEqual(self.c.pending(), [])

    def test_cursor_rejection_restarts_baseline_safely(self):
        self.c.poll(FakeClient(page(cursor="old")), max_pages=1, now=10000)
        client = FakeClient(CursorRejected(), page((1, 2)))
        self.c.poll(client, now=10001)
        self.assertEqual(client.calls, ["old", None])
        self.assertEqual(self.c.pending(), [])

    def test_expired_cursor_restarts(self):
        self.c.poll(FakeClient(page(cursor="old")), max_pages=1, now=10000)
        client = FakeClient(page((2,)))
        self.c.poll(client, now=10000 + 86400)
        self.assertEqual(client.calls, [None])

    def test_cycle_rejected_without_page_write(self):
        client = FakeClient(page(cursor="a"), page((2,), "b"), page((3,), "a"))
        with self.assertRaises(FeedError):
            self.c.poll(client, now=10000)
        self.assertEqual(self.c.db.execute("SELECT count(*) FROM jobs").fetchone()[0], 2)
        self.assertEqual(self.c.db.execute("SELECT cursor FROM state").fetchone()[0], "b")

    def test_cooldown_no_fetch(self):
        self.c.poll(FakeClient(page()), now=10000)
        client = FakeClient()
        self.assertEqual(self.c.poll(client, now=10001)["status"], "cooldown")
        self.assertEqual(client.calls, [])

    def test_invalid_page_no_partial_write(self):
        data = json.loads(page((1, 2)))
        del data["jobs"][1]["jobTitle"]
        with self.assertRaises(FeedError):
            self.c.poll(FakeClient(json.dumps(data).encode()), now=10000)
        self.assertEqual(self.c.db.execute("SELECT count(*) FROM jobs").fetchone()[0], 0)

    def test_concurrent_writer_cannot_fetch(self):
        other = Collector(self.path)
        self.c.db.execute("BEGIN IMMEDIATE")
        try:
            import sqlite3
            with self.assertRaises(sqlite3.OperationalError):
                other.poll(FakeClient(), now=10000)
        finally:
            other.close()
            self.c.db.rollback()


class AdapterTests(unittest.TestCase):
    def test_plain_text_and_attribution(self):
        jobs, cursor = parse_page(page())
        self.assertIsNone(cursor)
        self.assertEqual(jobs[0]["description"], "Build APIs.")
        self.assertEqual(jobs[0]["attribution"], "Jobicy")
        self.assertEqual(jobs[0]["publishedAt"], "2026-11-27T12:00:00Z")

    def test_pub_date_normalization_rules(self):
        self.assertEqual(normalize_pub_date("2026-11-27 12:00:00"), "2026-11-27T12:00:00Z")
        self.assertEqual(normalize_pub_date("2026-11-27T07:00:00-05:00"), "2026-11-27T12:00:00Z")
        self.assertEqual(normalize_pub_date("2026-11-27T12:00:00.999Z"), "2026-11-27T12:00:00Z")
        self.assertEqual(normalize_pub_date("Fri, 27 Nov 2026 14:00:00 +0200"), "2026-11-27T12:00:00Z")
        self.assertEqual(normalize_pub_date("Fri, 27 Nov 2026 12:00:00"), "2026-11-27T12:00:00Z")
        for bad in (None, "", "   ", "not-a-date", "2026-02-30 12:00:00", "20261127", 12345):
            with self.subTest(bad=bad):
                self.assertIsNone(normalize_pub_date(bad))

    def test_unparseable_pub_date_does_not_fail_page(self):
        data = json.loads(page((1, 2)))
        data["jobs"][0]["pubDate"] = "not a real timestamp"
        data["jobs"][1]["pubDate"] = ""
        jobs, cursor = parse_page(json.dumps(data).encode())
        self.assertIsNone(cursor)
        self.assertEqual(len(jobs), 2)
        self.assertIsNone(jobs[0]["publishedAt"])
        self.assertIsNone(jobs[1]["publishedAt"])

    def test_invalid_envelopes_and_duplicate_ids(self):
        for body in (b"not json", b"[]", page((1, 1)), b'{"jobs":[]}'):
            with self.subTest(body=body), self.assertRaises(FeedError):
                parse_page(body)

    @patch("jobicy.time.sleep")
    @patch("jobicy.http.client.HTTPSConnection")
    def test_retries_and_fixed_host(self, connection, sleep):
        response = connection.return_value.getresponse.return_value
        response.status = 503
        response.getheader.return_value = None
        response.read.return_value = b"unavailable"
        with self.assertRaises(FeedError):
            JobicyClient().fetch()
        self.assertEqual(connection.call_count, 3)
        self.assertEqual(connection.call_args.args[0], "jobicy.com")

    @patch("jobicy.time.sleep")
    @patch("jobicy.http.client.HTTPSConnection")
    def test_redirect_oversize_and_long_retry_after(self, connection, sleep):
        response = connection.return_value.getresponse.return_value
        for status, body, retry in ((302, b"", None), (200, b"x" * 11, None), (429, b"", "120")):
            response.status, response.read.return_value, response.getheader.return_value = status, body, retry
            connection.reset_mock()
            with self.assertRaises(FeedError):
                JobicyClient(max_bytes=10).fetch()
            self.assertEqual(connection.call_count, 1)


if __name__ == "__main__":
    unittest.main()
