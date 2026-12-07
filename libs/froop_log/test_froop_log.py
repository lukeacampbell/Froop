"""OPS-T08 criteria 1 and 2: the logging helper (no AWS, no network)."""
import io
import json

import pytest

from froop_log import METRICS, Logger


def lines(stream):
    return [json.loads(line) for line in stream.getvalue().splitlines()]


def logger(**kwargs):
    stream = io.StringIO()
    return Logger("scraper", environment="dev", stream=stream, clock=lambda: 1700000000.5, **kwargs), stream


def test_1_json_line_with_service_environment_request_id_and_trace_ids():
    log, stream = logger()
    log.for_request("req-1").info("posting_seen", sourceId="jobicy", postingKey="P#1", sub="abc-123", docId="d1")
    [record] = lines(stream)
    assert record == {"level": "INFO", "event": "posting_seen", "service": "scraper", "environment": "dev",
                      "requestId": "req-1", "sourceId": "jobicy", "postingKey": "P#1", "sub": "abc-123", "docId": "d1"}


def test_1_environment_defaults_from_froop_env(monkeypatch):
    monkeypatch.setenv("FROOP_ENV", "dev")
    stream = io.StringIO()
    Logger("api", stream=stream).info("x")
    assert lines(stream)[0]["environment"] == "dev"


def test_1_drops_tokens_email_addresses_and_resume_text():
    jwt = "eyJhbGciOiJSUzI1NiJ9.eyJzdWIiOiJhYmMifQ.c2lnbmF0dXJl"
    resume = r"\section{Experience} Built a distributed system " * 10
    log, stream = logger()
    log.error(
        "failed",
        accessToken=jwt, idToken="x", Authorization="Bearer abc", refresh_token="r", password="p",
        email="student@pitt.edu", recipient="student@pitt.edu", header="Bearer abc.def",
        resumeText=resume, latex=r"\item hi", jobDescription="We want you", prompt="Rank these",
        body="{}", note=resume, claims={"email": "student@pitt.edu"}, items=["a"],
        token_like=jwt, stray=jwt, sub="abc-123", count=2, ok=True,
    )
    [record] = lines(stream)
    text = json.dumps(record)
    for leaked in (jwt, "student@pitt.edu", "Bearer", "Experience", "We want you", "Rank these", r"\item"):
        assert leaked not in text
    assert record["sub"] == "abc-123" and record["count"] == 2 and record["ok"] is True
    assert set(record) == {"level", "event", "service", "environment", "requestId", "sub", "count", "ok"}


def test_1_fields_cannot_overwrite_the_standard_ones():
    log, stream = logger()
    log.info("x", service="other", requestId="fake", level="DEBUG")
    record = lines(stream)[0]
    assert (record["service"], record["requestId"], record["level"]) == ("scraper", None, "INFO")


def test_2_the_ops_i04_metrics_are_defined():
    assert set(METRICS) == {"PostingsFound", "Matches", "PdfsRendered", "EmailsSent", "BedrockSpendUSD",
                            "DeferredWork", "InvalidRankingOutput"}


@pytest.mark.parametrize("name", sorted(METRICS))
def test_2_each_metric_is_written_as_emf(name):
    log, stream = logger()
    log.for_request("req-2").metric(name, 0.25 if name == "BedrockSpendUSD" else 3, sourceId="jobicy",
                                    email="student@pitt.edu")
    [record] = lines(stream)
    assert record["_aws"] == {"Timestamp": 1700000000500, "CloudWatchMetrics": [{
        "Namespace": "Froop", "Dimensions": [[]], "Metrics": [{"Name": name, "Unit": METRICS[name]}]}]}
    assert record[name] in (0.25, 3) and record["sourceId"] == "jobicy" and record["requestId"] == "req-2"
    assert "email" not in record


def test_2_namespace_comes_from_configuration(monkeypatch):
    monkeypatch.setenv("FROOP_METRICS_NAMESPACE", "FroopTest")
    stream = io.StringIO()
    Logger("matcher", stream=stream).metric("Matches", 1)
    assert lines(stream)[0]["_aws"]["CloudWatchMetrics"][0]["Namespace"] == "FroopTest"


def test_2_unknown_metrics_and_non_numbers_are_refused():
    log, _ = logger()
    with pytest.raises(ValueError):
        log.metric("Typo", 1)
    with pytest.raises(TypeError):
        log.metric("Matches", "1")
