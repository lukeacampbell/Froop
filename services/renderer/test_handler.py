"""DEL-T04: the Renderer Lambda, one test group per acceptance criterion. No TeX needed: rendering is faked."""
import json

import boto3
import pytest
from froop_logging import Logger
from moto import mock_aws

import froop_keys
from experience_bank import ExperienceBank
from experience_bank.testing import sample_items, seed_bank
from froop_keys.testing import create_table
from handler import UnsupportedMessage, lambda_handler, pdf_key, process_message

ALEX = "aaaaaaaa-0000-0000-0000-000000000001"
KEY = "jobicy.42"
BUCKET = "froop-test-resumes"
DOC = "doc1"


class Notifier:
    def __init__(self, fail=False):
        self.calls, self.fail = [], fail

    def invoke(self, **kwargs):
        if self.fail:
            raise RuntimeError("Lambda unavailable")
        self.calls.append(kwargs)


@pytest.fixture
def env():
    with mock_aws():
        dynamo = boto3.resource("dynamodb", region_name="us-east-1")
        table = dynamo.Table(create_table(dynamo.meta.client))
        s3 = boto3.client("s3", region_name="us-east-1")
        s3.create_bucket(Bucket=BUCKET)
        seed_bank(table, ALEX, DOC)
        logs, rendered = [], []

        def run(message, notifier=None, render_fn=None):
            return process_message(
                message, bank=ExperienceBank(table, None, None), table=table, s3=s3, resumes_bucket=BUCKET,
                notifier=notifier or Notifier(), notifier_function="froop-dev-notifier",
                render_fn=render_fn or (lambda bank, msg: rendered.append(bank["docId"]) or b"%PDF fake"),
                log=Logger("renderer", out=logs.append))
        yield {"table": table, "s3": s3, "run": run, "logs": logs, "rendered": rendered}


def add_match(table, generation=1, mode="instant", **extra):
    table.put_item(Item=froop_keys.check_item({**froop_keys.match(ALEX, KEY), "itemType": "Match", "postingKey": KEY,
                                               "generation": generation, "deliveryMode": mode,
                                               "renderStatus": "pending", **extra}))


def message(generation=1, request="req-1", reason="new_match", doc=DOC, **overrides):
    items = sample_items(DOC)
    role, bullet = items[4]["itemId"], items[5]["itemId"]  # Software Intern and its first bullet
    return {"schemaVersion": 1, "sub": ALEX, "postingKey": KEY, "docId": doc, "requestId": request,
            "generation": generation, "reason": reason,
            "rankedExperiences": [{"roleId": role, "score": 0.9, "rankedBullets": [{"bulletId": bullet, "score": 0.9}]}],
            "rankedProjects": [], "skills": [], **overrides}


def match_of(env):
    return env["table"].get_item(Key=froop_keys.match(ALEX, KEY))["Item"]


# Criterion 1: schemaVersion 1 only ---------------------------------------------------------------------

@pytest.mark.parametrize("bad", [{"schemaVersion": 2}, {"schemaVersion": None}, {"reason": "other"}])
def test_1_unknown_messages_fail_visibly(env, bad):
    add_match(env["table"])
    with pytest.raises(UnsupportedMessage):
        env["run"]({**message(), **bad})


def test_1_handler_reports_bad_records_so_they_reach_the_dlq(env, monkeypatch):
    import handler
    monkeypatch.setattr(handler, "_from_env", lambda: {})
    result = lambda_handler({"Records": [{"messageId": "m1", "body": json.dumps({"schemaVersion": 99})}]}, None)
    assert result == {"batchItemFailures": [{"itemIdentifier": "m1"}]}


def test_7_exception_text_with_resume_words_never_reaches_the_log(env, monkeypatch, capsys):
    import handler
    bullet = "Led a team of 5 engineers at Acme Corp building the payments platform"

    def boom(*args, **kwargs):
        raise ValueError(f"Bullet 3: {bullet}")

    monkeypatch.setattr(handler, "_from_env", lambda: {})
    monkeypatch.setattr(handler, "process_message", boom)
    result = lambda_handler({"Records": [{"messageId": "m1", "body": "{}"}]}, None)
    out = capsys.readouterr().out
    assert result == {"batchItemFailures": [{"itemIdentifier": "m1"}]}
    assert "ValueError" in out and bullet not in out and "Acme" not in out
    # the helper itself also refuses the message when a caller passes exc=
    log = Logger("renderer", out=env["logs"].append)
    try:
        boom()
    except ValueError as err:
        log.error("failed", exc=err)
    assert bullet not in " ".join(env["logs"])


# Criterion 2: repeats and stale generations are dropped ---------------------------------------------------

def test_2_a_repeated_request_is_dropped(env):
    add_match(env["table"])
    assert env["run"](message()) == "rendered"
    assert env["run"](message()) == "dropped_repeat"
    assert len(env["rendered"]) == 1


def test_2_an_older_generation_is_dropped(env):
    add_match(env["table"], generation=3)
    assert env["run"](message(generation=2)) == "dropped_stale"
    assert env["rendered"] == [] and match_of(env)["renderStatus"] == "pending"


def test_2_a_newer_request_while_rendering_wins(env):
    add_match(env["table"], generation=1)

    def bump_then_render(bank, msg):
        env["table"].update_item(Key=froop_keys.match(ALEX, KEY), UpdateExpression="SET generation = :g",
                                 ExpressionAttributeValues={":g": 2})
        return b"%PDF"

    assert env["run"](message(), render_fn=bump_then_render) == "dropped_stale"
    assert match_of(env)["renderStatus"] == "pending"


# Criterion 3: a replaced bank is skipped, with no email and no retry ----------------------------------------

def test_3_wrong_doc_id_is_skipped(env):
    add_match(env["table"])
    notifier = Notifier()
    assert env["run"](message(doc="old-doc"), notifier=notifier) == "skipped"
    m = match_of(env)
    assert (m["renderStatus"], m["renderReason"]) == ("skipped", "bank_replaced") and notifier.calls == []


def test_3_missing_items_are_skipped(env):
    add_match(env["table"])
    msg = message()
    msg["rankedExperiences"][0]["rankedBullets"].append({"bulletId": f"{DOC}.9999", "score": 0.1})
    assert env["run"](msg) == "skipped" and env["rendered"] == []


# Criterion 4: one PDF per generation, never overwritten ------------------------------------------------------

def test_4_pdf_is_stored_under_its_generation(env):
    add_match(env["table"], generation=2)
    env["run"](message(generation=2))
    body = env["s3"].get_object(Bucket=BUCKET, Key=f"resume/{ALEX}/{KEY}/g2.pdf")["Body"].read()
    assert body == b"%PDF fake"


def test_4_an_existing_file_is_never_overwritten(env):
    add_match(env["table"])
    env["s3"].put_object(Bucket=BUCKET, Key=pdf_key(ALEX, KEY, 1), Body=b"%PDF original")
    env["run"](message())
    assert env["s3"].get_object(Bucket=BUCKET, Key=pdf_key(ALEX, KEY, 1))["Body"].read() == b"%PDF original"


class RacingS3:
    """An S3 client where another delivery writes the same key just before this one does."""

    def __init__(self, s3, competing_body=b"%PDF other delivery", error=None):
        self.s3, self.competing_body, self.error, self.raced = s3, competing_body, error, False

    def __getattr__(self, name):
        return getattr(self.s3, name)

    def put_object(self, **kwargs):
        if not self.raced:
            self.raced = True
            if self.error:
                raise self.s3.exceptions.ClientError({"Error": {"Code": self.error}}, "PutObject")
            self.s3.put_object(Bucket=kwargs["Bucket"], Key=kwargs["Key"], Body=self.competing_body)
        return self.s3.put_object(**kwargs)


def test_4_two_deliveries_racing_never_overwrite_the_pdf(env):
    """Luke Campbell's PR #24 review: both saw no file, and the second write replaced the first."""
    add_match(env["table"])
    racing = RacingS3(env["s3"])
    from handler import process_message as run_with
    outcome = run_with(message(), bank=ExperienceBank(env["table"], None, None), table=env["table"], s3=racing,
                       resumes_bucket=BUCKET, notifier=Notifier(), notifier_function="f",
                       render_fn=lambda bank, msg: b"%PDF this delivery", log=Logger("renderer", out=env["logs"].append))
    assert outcome == "rendered"  # a duplicate delivery still finishes the delivery state
    body = env["s3"].get_object(Bucket=BUCKET, Key=pdf_key(ALEX, KEY, 1))["Body"].read()
    assert body == b"%PDF other delivery"
    assert match_of(env)["renderStatus"] == "rendered"


def test_4_a_write_still_in_progress_elsewhere_is_retried(env):
    add_match(env["table"])
    racing = RacingS3(env["s3"], error="ConditionalRequestConflict")
    from handler import process_message as run_with
    with pytest.raises(Exception):
        run_with(message(), bank=ExperienceBank(env["table"], None, None), table=env["table"], s3=racing,
                 resumes_bucket=BUCKET, notifier=Notifier(), notifier_function="f",
                 render_fn=lambda bank, msg: b"%PDF this delivery", log=Logger("renderer", out=env["logs"].append))
    assert match_of(env)["renderStatus"] == "pending"  # nothing marked rendered; SQS retries


def test_4_keys_are_validated():
    with pytest.raises(ValueError):
        pdf_key(ALEX, "../escape", 1)


# Criterion 5: conditional writes; generation is never changed -------------------------------------------------

def test_5_delivery_state_is_written_and_generation_untouched(env):
    add_match(env["table"], generation=4)
    env["run"](message(generation=4, request="req-9"))
    m = match_of(env)
    assert (m["renderStatus"], m["pdfKey"], m["requestId"], int(m["generation"])) == (
        "rendered", f"resume/{ALEX}/{KEY}/g4.pdf", "req-9", 4)


def test_5_a_render_that_cant_fit_is_marked_failed(env):
    add_match(env["table"])

    class FitFailed(Exception):
        reason = "does_not_fit"

    def fail(bank, msg):
        raise FitFailed()

    assert env["run"](message(), render_fn=fail) == "failed"
    assert (match_of(env)["renderStatus"], match_of(env)["renderReason"]) == ("failed", "does_not_fit")


# Two deliveries of one request both start while it's pending (SQS delivers at least once).
# The first terminal write wins; a later one changes nothing and never notifies (PR #24 review).

def test_5_a_delayed_failure_never_replaces_rendered(env):
    add_match(env["table"], mode="instant")
    notifier = Notifier()

    def the_other_delivery_renders_first_then_this_one_fails(bank, msg):
        assert env["run"](message(), notifier=notifier) == "rendered"
        raise RuntimeError("compile error")

    assert env["run"](message(), render_fn=the_other_delivery_renders_first_then_this_one_fails) == "dropped_repeat"
    m = match_of(env)
    assert (m["renderStatus"], m["pdfKey"], "renderReason" in m) == ("rendered", f"resume/{ALEX}/{KEY}/g1.pdf", False)
    assert len(notifier.calls) == 1


def test_5_a_delayed_render_never_replaces_failed_or_notifies(env):
    add_match(env["table"], mode="instant")
    notifier = Notifier()

    def fail(bank, msg):
        raise RuntimeError("compile error")

    def the_other_delivery_fails_first(bank, msg):
        assert env["run"](message(), render_fn=fail) == "failed"
        return b"%PDF late"

    assert env["run"](message(), notifier=notifier, render_fn=the_other_delivery_fails_first) == "dropped_repeat"
    assert (match_of(env)["renderStatus"], match_of(env)["renderReason"]) == ("failed", "RuntimeError")
    assert notifier.calls == [] and "notifyStatus" not in match_of(env)


def test_5_a_delayed_skip_never_replaces_rendered(env):
    add_match(env["table"], mode="instant")

    def the_other_delivery_renders_then_the_bank_is_replaced(bank, msg):
        assert env["run"](message()) == "rendered"
        return b"%PDF"

    class ReplacedBank(ExperienceBank):
        def get_bank(self, sub):
            the_other_delivery_renders_then_the_bank_is_replaced(None, None)
            return {**super().get_bank(sub), "docId": "newer-doc"}

    outcome = process_message(message(), bank=ReplacedBank(env["table"], None, None), table=env["table"], s3=env["s3"],
                              resumes_bucket=BUCKET, notifier=Notifier(), notifier_function="f",
                              render_fn=lambda b, m: b"%PDF", log=Logger("renderer", out=env["logs"].append))
    assert outcome == "dropped_repeat" and match_of(env)["renderStatus"] == "rendered"


def test_5_a_regeneration_replaces_the_previous_requests_finished_state(env):
    add_match(env["table"], generation=1)
    assert env["run"](message(generation=1, request="req-1")) == "rendered"
    env["table"].update_item(Key=froop_keys.match(ALEX, KEY), UpdateExpression="SET generation = :g",
                             ExpressionAttributeValues={":g": 2})  # a regeneration is admitted (DB-I04 amendment A)
    assert env["run"](message(generation=2, request="req-2", reason="regenerate")) == "rendered"
    m = match_of(env)
    assert (m["requestId"], m["pdfKey"]) == ("req-2", f"resume/{ALEX}/{KEY}/g2.pdf")


# Criterion 6: the match's own deliveryMode decides; instant new matches invoke the Notifier -----------------------

def test_6_instant_new_match_invokes_the_notifier_after_the_write(env):
    add_match(env["table"], mode="instant")
    notifier = Notifier()
    env["run"](message(), notifier=notifier)
    call = notifier.calls[0]
    assert call["InvocationType"] == "Event" and call["FunctionName"] == "froop-dev-notifier"
    assert json.loads(call["Payload"]) == {"schemaVersion": 1, "mode": "instant", "sub": ALEX, "postingKey": KEY,
                                           "generation": 1}
    assert match_of(env)["notifyStatus"] == "pending"


@pytest.mark.parametrize("mode", ["hourly", "daily"])
def test_6_digest_matches_never_invoke_the_notifier(env, mode):
    add_match(env["table"], mode=mode)
    notifier = Notifier()
    env["run"](message(), notifier=notifier)
    assert notifier.calls == [] and match_of(env)["renderStatus"] == "rendered"


def test_6_a_regeneration_never_invokes_the_notifier(env):
    add_match(env["table"], mode="instant")
    notifier = Notifier()
    env["run"](message(reason="regenerate"), notifier=notifier)
    assert notifier.calls == [] and "notifyStatus" not in match_of(env)


def test_6_a_failed_invoke_doesnt_fail_the_render(env):
    add_match(env["table"], mode="instant")
    assert env["run"](message(), notifier=Notifier(fail=True)) == "rendered"
    assert any("notifier_invoke_failed" in line for line in env["logs"])


# Criterion 7: logs carry IDs, never resume text ------------------------------------------------------------------

def test_7_logs_have_ids_and_no_resume_text(env):
    add_match(env["table"])
    env["run"](message())
    logged = [json.loads(line) for line in env["logs"]]
    assert {(entry["sub"], entry["postingKey"], entry["generation"]) for entry in logged} == {(ALEX, KEY, 1)}
    text = " ".join(env["logs"])
    for item in sample_items(DOC):
        if "text" in item and len(item["text"]) > 8:
            assert item["text"] not in text


# End to end with real TeX (runs in the Renderer image) -------------------------------------------------------

@pytest.mark.skipif(__import__("shutil").which("pdflatex") is None, reason="pdflatex isn't installed (runs in the image)")
def test_end_to_end_renders_a_real_one_page_pdf(env):
    from fit import fit_resume
    add_match(env["table"])
    outcome = env["run"](message(), render_fn=lambda bank, msg: fit_resume(bank, msg, emit_metric=lambda n: None).pdf)
    body = env["s3"].get_object(Bucket=BUCKET, Key=pdf_key(ALEX, KEY, 1))["Body"].read()
    assert outcome == "rendered" and body.startswith(b"%PDF")


# OPS-T08 (OPS-Q15): logs and the PdfsRendered metric go through libs/froop_logging ---------------------------

def _stdout_lines(capsys):
    return [json.loads(line) for line in capsys.readouterr().out.splitlines() if line.strip()]


def test_logs_go_through_the_shared_helper(env):
    add_match(env["table"])
    env["run"](message())
    entry = json.loads(env["logs"][-1])
    assert (entry["service"], entry["level"], entry["message"], entry["outcome"]) == ("renderer", "INFO", "rendered",
                                                                                      "rendered")
    assert "component" not in entry and "environment" in entry


def test_a_winning_render_emits_pdfs_rendered_once(env, capsys):
    add_match(env["table"])
    capsys.readouterr()
    env["run"](message())
    env["run"](message())  # the repeat is dropped and counts nothing
    metrics = [line for line in _stdout_lines(capsys) if "_aws" in line]
    assert [m.get("PdfsRendered") for m in metrics] == [1]
    assert metrics[0]["_aws"]["CloudWatchMetrics"][0]["Namespace"] == "Froop/Delivery"


def test_skipped_and_failed_renders_emit_no_pdf_metric(env, capsys):
    add_match(env["table"])

    def broken(bank, msg):
        raise RuntimeError("cannot fit")
    capsys.readouterr()
    assert env["run"](message(), render_fn=broken) == "failed"
    assert not any("PdfsRendered" in line for line in _stdout_lines(capsys))


def test_handler_errors_are_logged_with_the_request_id(env, monkeypatch, capsys):
    import types

    import handler
    monkeypatch.setattr(handler, "_from_env", lambda: {
        "bank": ExperienceBank(env["table"], None, None), "table": env["table"], "s3": env["s3"],
        "resumes_bucket": BUCKET, "notifier": Notifier(), "notifier_function": "froop-dev-notifier",
        "render_fn": lambda bank, msg: b"%PDF fake"})
    capsys.readouterr()
    lambda_handler({"Records": [{"messageId": "m1", "body": json.dumps({"schemaVersion": 99})}]},
                   types.SimpleNamespace(aws_request_id="lambda-req-7"))
    [entry] = _stdout_lines(capsys)
    assert (entry["service"], entry["level"], entry["requestId"], entry["errorType"], entry["messageId"]) == (
        "renderer", "ERROR", "lambda-req-7", "UnsupportedMessage", "m1")

# DEL-T08 criterion 3: the optional rankedSectionBullets is checked against the bank -----------------------------

def test_t08_3_section_bullet_ids_are_accepted_and_passed_to_the_renderer(env):
    add_match(env["table"])
    seen = []
    section_bullet = sample_items(DOC)[6]["itemId"]
    msg = message(rankedSectionBullets=[{"bulletId": section_bullet, "score": 0.4}])
    assert env["run"](msg, render_fn=lambda bank, m: seen.append(m["rankedSectionBullets"]) or b"%PDF") == "rendered"
    assert seen == [[{"bulletId": section_bullet, "score": 0.4}]]


def test_t08_3_an_unknown_section_bullet_id_is_skipped_like_other_ranked_ids(env):
    add_match(env["table"])
    msg = message(rankedSectionBullets=[{"bulletId": f"{DOC}.9999", "score": 0.4}])
    assert env["run"](msg) == "skipped" and env["rendered"] == []
    m = match_of(env)
    assert (m["renderStatus"], m["renderReason"]) == ("skipped", "bank_replaced")
