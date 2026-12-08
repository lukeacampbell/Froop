"""OPS-T17 criteria 2 and 3: the live log scan, against moto's CloudWatch Logs."""
import boto3
import pytest
from moto import mock_aws

import log_privacy_scan as scan_module
from testing import EMAIL, POSTING_PHRASE, RESUME_PHRASE, TOKEN, leaks

NOW = 1_796_760_000
REAL_LOOKING = "student.person@pitt.edu"


@pytest.fixture
def logs(monkeypatch):
    for name in ("AWS_PROFILE", "AWS_DEFAULT_PROFILE", "AWS_SESSION_TOKEN"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "testing")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "testing")
    with mock_aws():
        client = boto3.client("logs", region_name="us-east-1")

        def group(name, *messages, at=NOW):
            client.create_log_group(logGroupName=name)
            client.create_log_stream(logGroupName=name, logStreamName="s")
            if messages:
                client.put_log_events(logGroupName=name, logStreamName="s", logEvents=[
                    {"timestamp": at * 1000 + i, "message": m} for i, m in enumerate(messages)])
        yield client, group


def test_ops_t17_criterion_2_counts_hits_per_group_in_the_window_only(logs):
    client, group = logs
    group("/aws/lambda/froop-dev-parser", '{"message":"parsed","sub":"a"}', f"oops {RESUME_PHRASE}")
    group("/aws/lambda/froop-dev-notifier", f"to {EMAIL}", f"{TOKEN}", f"to {REAL_LOOKING}")
    group("/aws/lambda/froop-dev-scraper", f"{POSTING_PHRASE}", at=NOW - 3 * 86400)  # outside the window
    group("/aws/lambda/froop-prod-parser", f"{RESUME_PHRASE}")  # another environment
    found = scan_module.scan(client, prefix="/aws/lambda/froop-dev-", start_ms=(NOW - 3600) * 1000,
                             end_ms=(NOW + 3600) * 1000)
    assert set(found) == {f"/aws/lambda/froop-dev-{n}" for n in ("parser", "notifier", "scraper")}
    parser, notifier, scraper = (found[f"/aws/lambda/froop-dev-{n}"] for n in ("parser", "notifier", "scraper"))
    assert (parser["events"], parser["resume_phrase"], parser["email_shaped"]) == (2, 1, 0)
    assert (notifier["email"], notifier["email_shaped"], notifier["token"], notifier["jwt_shaped"]) == (1, 2, 1, 1)
    assert scraper["events"] == 0 and scraper["posting_phrase"] == 0


def test_ops_t17_criterion_2_exit_code_is_1_on_any_hit_and_0_when_clean(logs, capsys):
    client, group = logs
    group("/aws/lambda/froop-dev-matcher", '{"message":"complete","pages":5}')
    assert scan_module.main(["--hours", "2"], logs=client, clock=lambda: NOW + 60) == 0
    assert "1 log group(s), 0 hit(s)" in capsys.readouterr().out
    group("/aws/lambda/froop-dev-api", f"Authorization: Bearer {TOKEN}")
    assert scan_module.main(["--start", str(NOW - 60), "--end", str(NOW + 60)], logs=client) == 1


def test_ops_t17_criterion_3_output_holds_no_canary_and_no_address(logs, capsys):
    client, group = logs
    group("/aws/lambda/froop-dev-notifier", f"{RESUME_PHRASE} {POSTING_PHRASE} {EMAIL} {TOKEN} {REAL_LOOKING}")
    assert scan_module.main(["--hours", "1"], logs=client, clock=lambda: NOW + 60) == 1
    out = capsys.readouterr()
    text = out.out + out.err
    assert leaks(text) == [] and "@" not in text and "pitt" not in text
    assert "/aws/lambda/froop-dev-notifier: 1 events" in text
