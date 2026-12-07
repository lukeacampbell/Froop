"""OPS-T08 criteria 1 and 2: the logging helper (no AWS, no network)."""
import json
from types import SimpleNamespace

import pytest

import froop_logging
from froop_logging import METRICS, Logger, emf_line, emit_metric, environment_name

EMAIL = "student.name+froop@pitt.edu"
JWT = "eyJhbGciOiJSUzI1NiJ9.eyJzdWIiOiJhYmMifQ.c2lnbmF0dXJl"
RESUME_LINE = "Built a distributed cache in Rust that cut p99 latency by 40 percent for 2M users"
JOB_TEXT = "We are looking for a Software Engineer Intern to join our platform team. " * 10
PROMPT = "You are ranking bullets. Bullets: 1. Built a distributed cache..."


def capture(**kwargs):
    lines = []
    log = Logger("parser", environment="dev", out=lines.append, clock=lambda: 1765000000.0, **kwargs)
    return log, lines


def parsed(lines):
    return [json.loads(line) for line in lines]


# Criterion 1: JSON logs with the service, the environment, a request ID, and the correlation keys.

def test_1_every_line_is_json_with_service_environment_and_request_id():
    log, lines = capture()
    log.for_request(SimpleNamespace(aws_request_id="req-123")).info("bank_parsed", sections=4)
    (line,) = parsed(lines)
    assert line == {"timestamp": 1765000000.0, "level": "INFO", "service": "parser", "environment": "dev",
                    "message": "bank_parsed", "requestId": "req-123", "sections": 4}


def test_1_correlation_keys_are_kept_with_the_interface_spelling():
    log, lines = capture()
    log.bind(sourceId="jobicy", postingKey="POSTING#abc").bind(sub="0f1e-uuid", docId="doc-9").warning("deferred")
    (line,) = parsed(lines)
    assert {k: line[k] for k in ("sourceId", "postingKey", "sub", "docId")} == {
        "sourceId": "jobicy", "postingKey": "POSTING#abc", "sub": "0f1e-uuid", "docId": "doc-9"}
    assert line["level"] == "WARNING"


def test_1_bind_does_not_change_the_parent_logger():
    log, lines = capture()
    log.bind(sub="a").info("one")
    log.info("two")
    assert "sub" not in parsed(lines)[1]


def test_1_request_id_can_be_given_directly_and_a_missing_one_is_left_out():
    log, lines = capture()
    log.for_request(request_id="r-1").info("x")
    log.for_request(SimpleNamespace()).info("y")
    first, second = parsed(lines)
    assert first["requestId"] == "r-1" and "requestId" not in second


def test_1_environment_comes_from_the_setting_or_the_function_name():
    assert environment_name({"FROOP_ENVIRONMENT": "prod"}) == "prod"
    assert environment_name({"AWS_LAMBDA_FUNCTION_NAME": "froop-dev-parser"}) == "dev"
    assert environment_name({"AWS_LAMBDA_FUNCTION_NAME": "something"}) == "local"
    assert environment_name({}) == "local"


def test_1_a_field_cannot_overwrite_the_standard_fields():
    log, lines = capture()
    log.info("real", service="spoofed", level="DEBUG")
    (line,) = parsed(lines)
    assert line["service"] == "parser" and line["level"] == "INFO"
    assert line["field_service"] == "spoofed"


@pytest.mark.parametrize("name", ["token", "id_token", "accessToken", "Authorization", "refresh-token", "password",
                                  "clientSecret", "sessionToken"])
def test_1_token_fields_are_dropped(name):
    log, lines = capture()
    log.info("signed_in", **{name: JWT, "sub": "u-1"})
    (line,) = parsed(lines)
    assert name not in line and JWT not in lines[0] and line["sub"] == "u-1"


@pytest.mark.parametrize("name", ["email", "emailAddress", "to", "recipient", "recipients", "studentEmail", "username"])
def test_1_email_fields_are_dropped(name):
    log, lines = capture()
    log.info("digest_sent", **{name: [EMAIL]})
    assert EMAIL not in lines[0] and name not in parsed(lines)[0]


@pytest.mark.parametrize("name", ["resumeText", "text", "tex", "latex", "bullets", "lines", "entries", "content", "body"])
def test_1_resume_text_fields_are_dropped(name):
    log, lines = capture()
    log.info("parsed", **{name: RESUME_LINE})
    assert RESUME_LINE not in lines[0] and name not in parsed(lines)[0]


@pytest.mark.parametrize("name", ["description", "jobDescription", "html", "summary", "posting"])
def test_1_job_description_fields_are_dropped(name):
    log, lines = capture()
    log.info("scraped", **{name: JOB_TEXT})
    assert "Software Engineer Intern" not in lines[0]


@pytest.mark.parametrize("name", ["prompt", "systemPrompt", "messages", "input", "output", "modelOutput", "completion"])
def test_1_prompt_and_model_fields_are_dropped(name):
    log, lines = capture()
    log.info("ranked", **{name: PROMPT})
    assert "ranking bullets" not in lines[0]


def test_1_dropped_fields_are_dropped_inside_nested_values_too():
    log, lines = capture()
    log.info("ranked", result={"status": "ok", "prompt": PROMPT, "items": [{"text": RESUME_LINE, "id": 3}]})
    (line,) = parsed(lines)
    assert line["result"] == {"status": "ok", "items": [{"id": 3}]}


def test_1_emails_and_tokens_in_any_string_are_masked():
    log, lines = capture()
    log.info(f"mail to {EMAIL} failed", detail=f"Authorization: Bearer {JWT}", note=f"id {JWT}",
             link="https://d1.cloudfront.net/r.pdf?Expires=1&Signature=abcDEF&Key-Pair-Id=K1")
    (line,) = parsed(lines)
    text = lines[0]
    assert EMAIL not in text and JWT not in text and "abcDEF" not in text and "K1" not in text
    assert line["message"] == "mail to [email] failed"
    assert line["detail"] == "Authorization: Bearer [token]"


def test_1_long_strings_are_cut_so_free_text_cannot_be_logged_whole():
    log, lines = capture()
    log.info("odd", reason=JOB_TEXT)
    (line,) = parsed(lines)
    assert len(line["reason"]) <= froop_logging.MAX_STRING + len("...[cut]")
    assert line["reason"].endswith("...[cut]")


def test_1_unknown_objects_are_never_written_by_repr():
    class Secretive:
        def __repr__(self):
            return RESUME_LINE

    log, lines = capture()
    log.info("odd", thing=Secretive(), raw_bytes=b"\x00abc")
    (line,) = parsed(lines)
    assert line["thing"] == "[Secretive]" and RESUME_LINE not in lines[0]


def test_1_errors_log_the_type_and_where_never_the_message():
    log, lines = capture()
    try:
        raise ValueError(f"Bullet 3: {RESUME_LINE} {EMAIL}")
    except ValueError as err:
        log.error("send_failed", exc=err)
        log.exception("send_failed_again")
    first, second = parsed(lines)
    for line in (first, second):
        assert line["level"] == "ERROR" and line["errorType"] == "ValueError"
        assert "error" not in line
        assert line["errorAt"][-1].startswith("test_logging.py:")
    assert EMAIL not in "".join(lines) and RESUME_LINE not in "".join(lines)


def test_1_dropped_fields_are_counted_without_their_names():
    log, lines = capture()
    log.info("x", resume="a", prompt="b", kept=1)
    (line,) = parsed(lines)
    assert line["droppedFields"] == 2 and line["kept"] == 1 and "resume" not in lines[0]


def test_1_non_finite_numbers_are_written_as_strings_so_the_line_is_valid_json():
    log, lines = capture()
    log.info("x", score=float("nan"), big=float("inf"), nested={"v": float("-inf")}, ok=1.5)
    assert "NaN" not in lines[0].replace("[nan]", "") and "Infinity" not in lines[0].replace("[inf]", "").replace("[-inf]", "")
    (line,) = parsed(lines)
    assert line["score"] == "[nan]" and line["big"] == "[inf]" and line["nested"]["v"] == "[-inf]" and line["ok"] == 1.5


def test_2_identity_keys_are_refused_as_dimension_names():
    for key in ("sub", "postingKey", "docId", "sourceId"):
        with pytest.raises(ValueError):
            emf_line("Matches", 1, dimensions={key: "abc"})
    assert emf_line("Matches", 1, dimensions={"Caller": "matcher"})["Caller"] == "matcher"


@pytest.mark.parametrize("bad", [float("nan"), float("inf"), float("-inf")])
def test_2_non_finite_metric_values_are_rejected(bad):
    with pytest.raises(ValueError):
        emf_line("Matches", bad)
    with pytest.raises(ValueError):
        emit_metric("Matches", bad, out=lambda t: None)


def test_1_default_output_is_one_line_on_stdout(capsys):
    Logger("api", environment="dev").info("ok", sub="u")
    out = capsys.readouterr().out
    assert out.count("\n") == 1 and json.loads(out)["service"] == "api"


# Criterion 2: EMF metrics for postings found, matches, PDFs rendered, emails sent, Bedrock spend,
# deferred work, and invalid ranking output.

def test_2_every_metric_the_task_names_is_a_standard_metric():
    assert set(METRICS) == {"PostingsFound", "Matches", "PdfsRendered", "EmailsSent", "BedrockSpendMicroUsd",
                            "DeferredWork", "InvalidRankingOutput"}
    assert all(namespace.startswith("Froop/") for namespace, _ in METRICS.values())


@pytest.mark.parametrize("name", sorted(METRICS))
def test_2_a_standard_metric_is_valid_emf_without_dimensions(name):
    line = emf_line(name, 3, timestamp_ms=1765000000000)
    namespace, unit = METRICS[name]
    assert line == {"_aws": {"Timestamp": 1765000000000, "CloudWatchMetrics": [
        {"Namespace": namespace, "Dimensions": [[]], "Metrics": [{"Name": name, "Unit": unit}]}]}, name: 3}


def test_2_dimensions_add_a_second_dimension_set_and_keep_the_total():
    line = emf_line("BedrockSpendMicroUsd", 1250, dimensions={"Caller": "matcher"})
    directive = line["_aws"]["CloudWatchMetrics"][0]
    assert directive["Dimensions"] == [[], ["Caller"]]
    assert line["Caller"] == "matcher" and line["BedrockSpendMicroUsd"] == 1250


def test_2_emit_metric_writes_one_json_line():
    out = []
    emit_metric("EmailsSent", 1, out=out.append)
    (text,) = out
    assert json.loads(text)["EmailsSent"] == 1 and "\n" not in text


def test_2_standard_metrics_keep_their_namespace_and_unit():
    with pytest.raises(ValueError):
        emf_line("Matches", 1, namespace="Froop/Other")
    with pytest.raises(ValueError):
        emf_line("BedrockSpendMicroUsd", 1, unit="Count")


def test_2_custom_metrics_need_a_froop_namespace_and_a_known_unit():
    assert emf_line("RenderAttempts", 2, namespace="Froop/Delivery")["_aws"]["CloudWatchMetrics"][0]["Metrics"] == [
        {"Name": "RenderAttempts", "Unit": "Count"}]
    with pytest.raises(ValueError):
        emf_line("Whatever", 1)
    with pytest.raises(ValueError):
        emf_line("Whatever", 1, namespace="AWS/Lambda")
    with pytest.raises(ValueError):
        emf_line("Whatever", 1, namespace="Froop/X", unit="Furlongs")


@pytest.mark.parametrize("value", ["3", None, True])
def test_2_a_metric_value_must_be_a_number(value):
    with pytest.raises(ValueError):
        emf_line("Matches", value)


@pytest.mark.parametrize("dimensions", [{"email": "x"}, {"Caller": ""}, {"Caller": 3}, {"bad name": "x"},
                                        {f"D{i}": "x" for i in range(10)}])
def test_2_dimensions_cannot_carry_private_fields_or_break_emf(dimensions):
    with pytest.raises(ValueError):
        emf_line("Matches", 1, dimensions=dimensions)


def test_2_dimension_values_are_scrubbed():
    line = emf_line("Matches", 1, dimensions={"Caller": f"x {EMAIL}"})
    assert EMAIL not in json.dumps(line)
