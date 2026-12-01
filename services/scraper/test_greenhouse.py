"""JDM-T01 acceptance tests: offline, no provider or AWS calls."""

import copy
import json
import unittest
from unittest.mock import MagicMock, patch

from greenhouse import GreenhouseClient, PollError, board_token, parse_jobs


JOB = {"id": 123, "internal_job_id": 456, "title": "Engineer",
       "location": {"name": "Remote"},
       "absolute_url": "https://example.com/careers/123",
       "content": "&lt;p&gt;Build &amp; ship&lt;/p&gt;"}


def payload(jobs=None, total=None):
    jobs = [copy.deepcopy(JOB)] if jobs is None else jobs
    return json.dumps({"jobs": jobs, "meta": {
        "total": len(jobs) if total is None else total}}).encode()


class AdapterTests(unittest.TestCase):
    def test_tokens_and_board_urls(self):
        for source in ["Example_1", "https://boards.greenhouse.io/Example_1",
                       "https://job-boards.greenhouse.io/Example_1/"]:
            self.assertEqual(board_token(source), "Example_1")

    def test_invalid_sources_never_fetch(self):
        sources = ["", "x" * 129, "../foo", " foo", "foo\n",
                   "https://evil.test/foo", "http://boards.greenhouse.io/foo",
                   "https://user@boards.greenhouse.io/foo",
                   "https://boards.greenhouse.io:443/foo",
                   "https://boards.greenhouse.io/foo/jobs/123",
                   "https://boards.greenhouse.io/foo?x=1",
                   "https://boards.greenhouse.io/foo#x",
                   "https://boards.greenhouse.io/%66oo",
                   "https://boards.greenhouse.io/fo\no"]
        client = GreenhouseClient()
        with patch.object(client, "_request") as request:
            for source in sources:
                with self.subTest(source=source), self.assertRaises(ValueError):
                    client.fetch(source)
            request.assert_not_called()

    def test_parse_identity_and_encoded_html(self):
        job, = parse_jobs(payload())
        self.assertEqual(job.job_post_id, "123")
        self.assertEqual(job.description, "Build & ship")
        self.assertEqual(job.location, "Remote")

    def test_script_style_and_attributes_not_in_description(self):
        job = copy.deepcopy(JOB)
        job["content"] = '<p>Hello</p><script>alert(1)</script><style>x</style><a href="evil">World</a>'
        self.assertEqual(parse_jobs(payload([job]))[0].description, "Hello World")

    def test_complete_empty_board_is_valid(self):
        self.assertEqual(parse_jobs(payload([])), ())

    def test_partial_or_malformed_poll_never_returns_partial_jobs(self):
        invalid = [b"{", b"[]", b'{"jobs":[]}', payload(total=2),
                   payload([JOB, JOB]), payload([JOB, {}]), b"\xff"]
        for body in invalid:
            with self.subTest(body=body), self.assertRaises(PollError):
                parse_jobs(body)

    def test_required_fields(self):
        for key in ["id", "title", "location", "absolute_url", "content"]:
            job = copy.deepcopy(JOB)
            del job[key]
            with self.subTest(key=key), self.assertRaises(PollError):
                parse_jobs(payload([job]))
        for field, value in [("id", True), ("id", -1),
                             ("absolute_url", "javascript:alert(1)"),
                             ("content", "<script>only script</script>")]:
            job = dict(JOB, **{field: value})
            with self.subTest(field=field), self.assertRaises(PollError):
                parse_jobs(payload([job]))

    def test_retry_then_success(self):
        sleeps = []
        client = GreenhouseClient(sleep=sleeps.append)
        with patch.object(client, "_request", side_effect=[
                (429, {"retry-after": "3"}, b""), TimeoutError(),
                (200, {}, payload())]) as request:
            self.assertEqual(len(client.fetch("foo")), 1)
            self.assertEqual(request.call_count, 3)
            self.assertEqual(sleeps, [3, 2])

    def test_retry_after_cannot_exceed_budget(self):
        client = GreenhouseClient(sleep=MagicMock())
        with patch.object(client, "_request", return_value=(429, {"retry-after": "60"}, b"")) as req:
            with self.assertRaises(PollError):
                client.fetch("foo")
            self.assertEqual(req.call_count, 1)
            client.sleep.assert_not_called()

    def test_persistent_server_failure_has_three_attempts(self):
        client = GreenhouseClient(sleep=lambda _: None)
        with patch.object(client, "_request", return_value=(503, {}, b"")) as req:
            with self.assertRaisesRegex(PollError, "3 attempts"):
                client.fetch("foo")
            self.assertEqual(req.call_count, 3)

    def test_redirect_and_not_found_not_retried(self):
        for status in [301, 302, 307, 308, 404]:
            client = GreenhouseClient()
            with patch.object(client, "_request", return_value=(status, {"location": "https://evil.test"}, b"")) as req:
                with self.assertRaises(PollError):
                    client.fetch("foo")
                self.assertEqual(req.call_count, 1)

    @patch("greenhouse.http.client.HTTPSConnection")
    def test_fixed_host_path_and_no_authorization(self, factory):
        conn = factory.return_value
        response = conn.getresponse.return_value
        response.status = 200
        response.getheaders.return_value = []
        response.read1.side_effect = [payload(), b""]
        self.assertEqual(len(GreenhouseClient().fetch("foo")), 1)
        self.assertEqual(factory.call_args.args, ("boards-api.greenhouse.io",))
        self.assertEqual(conn.request.call_args.args, ("GET", "/v1/boards/foo/jobs?content=true"))
        self.assertNotIn("Authorization", conn.request.call_args.kwargs["headers"])
        conn.close.assert_called_once()

    @patch("greenhouse.http.client.HTTPSConnection")
    def test_stream_size_limit_without_content_length(self, factory):
        response = factory.return_value.getresponse.return_value
        response.status = 200
        response.getheaders.return_value = []
        response.read1.return_value = b"x" * 11
        with self.assertRaisesRegex(PollError, "size limit"):
            GreenhouseClient(max_bytes=10).fetch("foo")
        factory.return_value.close.assert_called_once()

    @patch("greenhouse.http.client.HTTPSConnection")
    def test_truncated_response(self, factory):
        response = factory.return_value.getresponse.return_value
        response.status = 200
        response.getheaders.return_value = [("Content-Length", "1000")]
        response.read1.side_effect = [payload(), b""]
        with self.assertRaisesRegex(PollError, "Truncated"):
            GreenhouseClient().fetch("foo")

    def test_total_deadline(self):
        now = [0.0]
        client = GreenhouseClient(clock=lambda: now[0])
        def slow(*args):
            now[0] = 36
            return 200, {}, payload()
        with patch.object(client, "_request", side_effect=slow):
            with self.assertRaisesRegex(PollError, "deadline"):
                client.fetch("foo")


if __name__ == "__main__":
    unittest.main()
