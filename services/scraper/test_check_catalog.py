import contextlib
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from check_catalog import apply_results, check_board, exclusive_run, replay_journal, run, select_boards
from greenhouse import PollError


class BatchTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.folder = Path(self.temp.name)
        self.catalog = {"provider": "greenhouse", "boards": [
            {"name": token, "boardToken": token, "status": "unverified",
             "apiUrl": f"https://boards-api.greenhouse.io/v1/boards/{token}/jobs?content=true"}
            for token in ["one", "two", "three"]]}
        (self.folder / "catalog.json").write_text(json.dumps(self.catalog))

    def result(self, token):
        return {"boardToken": token, "status": "verified", "jobCount": 2,
                "checkedAt": "2026-11-24T00:00:00+00:00"}

    def execute(self, **kwargs):
        with contextlib.redirect_stdout(io.StringIO()):
            return run(self.folder, workers=1, interval=0, **kwargs)

    def test_limit_and_resume_do_not_repeat_completed_boards(self):
        seen = []
        def check(token):
            seen.append(token)
            return self.result(token)
        self.execute(limit=1, checker=check)
        self.assertEqual(seen, ["one"])
        self.execute(checker=check)
        self.assertEqual(seen, ["one", "two", "three"])
        self.execute(checker=check)
        self.assertEqual(len(seen), 3)
        self.assertEqual(len((self.folder / "catalog-progress.jsonl").read_text().splitlines()), 3)

    def test_replay_recovers_result_when_snapshot_is_stale(self):
        (self.folder / "catalog-progress.jsonl").write_text(json.dumps(self.result("one")) + "\n")
        seen = []
        def check(token):
            seen.append(token)
            return self.result(token)
        self.execute(checker=check)
        self.assertEqual(seen, ["two", "three"])
        saved = json.loads((self.folder / "catalog.json").read_text())
        self.assertEqual([b["status"] for b in saved["boards"]], ["verified"] * 3)

    def test_incomplete_last_journal_line_is_repaired(self):
        path = self.folder / "progress.jsonl"
        complete = json.dumps(self.result("one")) + "\n"
        path.write_bytes(complete.encode() + b'{"boardToken":')
        checks = {}
        replay_journal(path, checks)
        self.assertEqual(list(checks), ["one"])
        self.assertEqual(path.read_text(), complete)

    def test_corrupt_complete_journal_line_is_not_silently_discarded(self):
        path = self.folder / "progress.jsonl"
        path.write_bytes(b"broken\n")
        with self.assertRaises(ValueError):
            replay_journal(path, {})
        self.assertEqual(path.read_bytes(), b"broken\n")

    def test_failed_recheck_removes_old_success_fields(self):
        self.catalog["boards"][0].update(jobCount=99, httpStatus=200)
        apply_results(self.catalog, {"one": {"status": "check_failed", "reason": "timeout"}})
        row = self.catalog["boards"][0]
        self.assertNotIn("jobCount", row)
        self.assertNotIn("httpStatus", row)
        self.assertEqual(row["name"], "one")

    def test_selection_modes(self):
        for b, status in zip(self.catalog["boards"], ["verified", "check_failed", "unverified"]):
            b["status"] = status
        self.assertEqual([b["boardToken"] for b in select_boards(self.catalog, "failed")], ["two"])
        self.assertEqual([b["boardToken"] for b in select_boards(self.catalog, "unverified")], ["three"])
        self.assertEqual(len(select_boards(self.catalog, "all")), 3)

    def test_interruption_retains_prior_results(self):
        def check(token):
            if token == "two":
                raise KeyboardInterrupt()
            return self.result(token)
        self.assertEqual(self.execute(checker=check), 130)
        saved = json.loads((self.folder / "catalog.json").read_text())
        self.assertEqual(saved["boards"][0]["status"], "verified")
        self.assertEqual(saved["boards"][1]["status"], "unverified")

    def test_second_process_lock_is_rejected_and_released(self):
        path = self.folder / "lock"
        with exclusive_run(path):
            with self.assertRaises(ValueError):
                with exclusive_run(path):
                    self.fail("Second lock acquired")
        with exclusive_run(path):
            pass

    def test_duplicate_catalog_is_rejected_before_network(self):
        self.catalog["boards"].append(self.catalog["boards"][0])
        (self.folder / "catalog.json").write_text(json.dumps(self.catalog))
        with self.assertRaises(ValueError):
            self.execute(checker=lambda _: self.fail("Unexpected request"))

    @patch("check_catalog.GreenhouseClient")
    def test_adapter_failure_is_saved_as_failure_not_empty(self, client):
        client.return_value.fetch.side_effect = PollError("Response exceeds size limit")
        result = check_board("one")
        self.assertEqual(result["status"], "check_failed")
        self.assertNotIn("jobCount", result)


if __name__ == "__main__":
    unittest.main()
