"""DEL-T05: instant emails, sent at most once. One test group per acceptance criterion (moto; no real AWS)."""
import email
import json
from email import policy

import boto3
import pytest
from froop_logging import Logger
from botocore.exceptions import ClientError
from moto import mock_aws

import froop_keys
from froop_keys.testing import create_table
from handler import UnsupportedEvent, lambda_handler, send_instant

ALEX = "aaaaaaaa-0000-0000-0000-000000000001"
KEY = "jobicy.42"
BUCKET = "froop-test-resumes"
SENDER = "froop@example.com"
ADDRESS = "alex@example.edu"
PDF = b"%PDF-1.5 fake resume"
SNAPSHOT = {"title": "Software Engineering Intern", "company": "Example Co", "location": "Remote, USA",
            "applyUrl": "https://jobicy.com/jobs/42-software-engineering-intern", "attribution": "Jobicy",
            "description": "SECRET-DESCRIPTION we build things"}


class RecordingSes:
    """The moto SES client, recording what was sent, or failing like SES would."""

    def __init__(self, client, error=None):
        self.client, self.error, self.sent = client, error, []

    def send_raw_email(self, **kwargs):
        if self.error:
            raise ClientError({"Error": {"Code": "MessageRejected", "Message": self.error}}, "SendRawEmail")
        self.sent.append(kwargs)
        return self.client.send_raw_email(**kwargs)


@pytest.fixture
def env():
    with mock_aws():
        dynamo = boto3.resource("dynamodb", region_name="us-east-1")
        table = dynamo.Table(create_table(dynamo.meta.client))
        s3 = boto3.client("s3", region_name="us-east-1")
        s3.create_bucket(Bucket=BUCKET)
        ses_client = boto3.client("ses", region_name="us-east-1")
        ses_client.verify_email_identity(EmailAddress=SENDER)
        logs = []
        table.put_item(Item=froop_keys.check_item({**froop_keys.profile(ALEX), "itemType": "Profile", "sub": ALEX,
                                                   "email": ADDRESS}))

        def run(event=None, ses=None, **overrides):
            ses = ses or RecordingSes(ses_client)
            outcome = send_instant(event or invoke(), table=table, s3=s3, ses=ses, resumes_bucket=BUCKET,
                                   sender=SENDER, clock=lambda: "2027-01-15T08:00:00Z", log=Logger("notifier", out=logs.append), **overrides)
            return outcome, ses
        yield {"table": table, "s3": s3, "ses_client": ses_client, "run": run, "logs": logs}


def invoke(generation=1, **overrides):
    return {"schemaVersion": 1, "mode": "instant", "sub": ALEX, "postingKey": KEY, "generation": generation,
            **overrides}


def add_match(env, generation=1, render="rendered", notify="pending", **extra):
    pdf_key = f"resume/{ALEX}/{KEY}/g{generation}.pdf"
    env["s3"].put_object(Bucket=BUCKET, Key=pdf_key, Body=PDF)
    item = {**froop_keys.match(ALEX, KEY), "itemType": "Match", "postingKey": KEY, "generation": generation,
            "deliveryMode": "instant", "renderStatus": render, "pdfKey": pdf_key, "postingSnapshot": SNAPSHOT,
            **extra}
    if notify:
        item["notifyStatus"] = notify
    env["table"].put_item(Item=froop_keys.check_item(item))


def match_of(env):
    return env["table"].get_item(Key=froop_keys.match(ALEX, KEY))["Item"]


def parsed(ses):
    return email.message_from_bytes(ses.sent[0]["RawMessage"]["Data"], policy=policy.default)


# Criterion 1: one email per match, PDF attached, from the configured sender to the Profile address -------

def test_1_one_email_with_the_pdf_attached(env):
    add_match(env)
    outcome, ses = env["run"]()
    assert outcome == "sent" and len(ses.sent) == 1
    assert ses.sent[0]["Source"] == SENDER and ses.sent[0]["Destinations"] == [ADDRESS]
    message = parsed(ses)
    assert (message["From"], message["To"]) == (SENDER, ADDRESS)
    attachments = list(message.iter_attachments())
    assert len(attachments) == 1 and attachments[0].get_content_type() == "application/pdf"
    assert attachments[0].get_content() == PDF and attachments[0].get_filename() == "resume.pdf"


def test_1_moto_ses_accepts_the_raw_message(env):
    add_match(env)
    assert env["run"]()[0] == "sent"
    assert env["ses_client"].get_send_quota()["SentLast24Hours"] > 0  # moto counts the To header and Destinations


def test_1_no_profile_address_fails_without_sending(env):
    env["table"].delete_item(Key=froop_keys.profile(ALEX))
    add_match(env)
    outcome, ses = env["run"]()
    assert outcome == "failed" and ses.sent == []
    assert (match_of(env)["notifyStatus"], match_of(env)["notifyReason"]) == ("failed", "no_email_address")


# Criterion 6: text and HTML parts with the posting details only ------------------------------------------

def test_6_text_and_html_parts_hold_only_the_posting_details(env):
    add_match(env)
    _, ses = env["run"]()
    message = parsed(ses)
    text = message.get_body(("plain",)).get_content()
    page = message.get_body(("html",)).get_content()
    for body in (text, page):
        for field in ("title", "company", "location", "applyUrl"):
            assert SNAPSHOT[field] in body
        assert "attached" in body and "SECRET-DESCRIPTION" not in body
    assert f'href="{SNAPSHOT["applyUrl"]}"' in page
    assert message["Subject"] == "New match: Software Engineering Intern at Example Co"


def test_6_posting_text_is_escaped_and_cant_add_headers(env):
    add_match(env, postingSnapshot={**SNAPSHOT, "title": "Intern <script>x</script>\r\nBcc: evil@example.com",
                                    "applyUrl": "javascript:alert(1)"})
    _, ses = env["run"]()
    message = parsed(ses)
    assert message["Bcc"] is None and "\n" not in message["Subject"]
    page = message.get_body(("html",)).get_content()
    assert "<script>" not in page and "&lt;script&gt;" in page and "javascript:" not in page


# Criterion 2: pending -> sending before sending; if that write fails, nothing is sent ----------------------

def test_2_the_claim_happens_before_the_send(env):
    add_match(env)
    seen = []

    class Watching(RecordingSes):
        def send_raw_email(self, **kwargs):
            seen.append(match_of(env)["notifyStatus"])
            return super().send_raw_email(**kwargs)

    env["run"](ses=Watching(env["ses_client"]))
    assert seen == ["sending"]


def test_2_a_lost_claim_sends_nothing(env):
    add_match(env)
    table = env["table"]
    real_update = table.update_item

    def racing_update(**kwargs):  # another attempt claims it between our read and our write
        table.update_item = real_update
        real_update(Key=froop_keys.match(ALEX, KEY), UpdateExpression="SET notifyStatus = :s",
                    ExpressionAttributeValues={":s": "sending"})
        return real_update(**kwargs)

    table.update_item = racing_update
    outcome, ses = env["run"]()
    assert outcome == "nothing_to_send" and ses.sent == []


# Criterion 3: sent after SES accepts; a crash leaves `sending`, never resent ---------------------------------

def test_3_accepted_email_is_marked_sent(env):
    add_match(env)
    env["run"]()
    m = match_of(env)
    assert (m["notifyStatus"], m["sentAt"], m["sendingSince"]) == ("sent", "2027-01-15T08:00:00Z",
                                                                   "2027-01-15T08:00:00Z")


def test_3_a_crash_after_claiming_leaves_sending_and_is_never_resent(env):
    add_match(env)

    class Crashing(RecordingSes):
        def send_raw_email(self, **kwargs):
            raise TimeoutError("Lambda timed out mid-send")

    with pytest.raises(TimeoutError):
        env["run"](ses=Crashing(env["ses_client"]))
    assert match_of(env)["notifyStatus"] == "sending"
    outcome, ses = env["run"]()  # the async retry
    assert outcome == "nothing_to_send" and ses.sent == []


# Criterion 4: an unverified sandbox recipient ends as failed with the reason ---------------------------------

def test_4_unverified_recipient_is_failed_with_the_reason(env):
    add_match(env)
    error = f"Email address is not verified. The following identities failed the check in region US-EAST-1: {ADDRESS}"
    outcome, _ = env["run"](ses=RecordingSes(env["ses_client"], error=error))
    m = match_of(env)
    assert outcome == "failed" and (m["notifyStatus"], m["notifyReason"]) == ("failed", "recipient_not_verified")
    assert not any(ADDRESS in line for line in env["logs"])


def test_4_other_rejections_keep_the_ses_code(env):
    add_match(env)
    env["run"](ses=RecordingSes(env["ses_client"], error="Message length is more than 10 MB"))
    assert match_of(env)["notifyReason"] == "ses_MessageRejected"


# Criterion 5: sends only for a rendered match at this generation with notifyStatus pending ----------------------

@pytest.mark.parametrize("state", [
    {"render": "pending"}, {"render": "skipped"}, {"render": "failed"},
    {"notify": "sending"}, {"notify": "sent"}, {"notify": "failed"}, {"notify": None},
])
def test_5_only_rendered_pending_matches_are_sent(env, state):
    add_match(env, **state)
    outcome, ses = env["run"]()
    assert outcome == "nothing_to_send" and ses.sent == []


@pytest.mark.parametrize("match_generation", [1, 3])
def test_5_a_different_generation_sends_nothing(env, match_generation):
    add_match(env, generation=match_generation)
    outcome, ses = env["run"](invoke(generation=2))
    assert outcome == "nothing_to_send" and ses.sent == []


def test_5_a_missing_match_sends_nothing(env):
    outcome, ses = env["run"]()
    assert outcome == "nothing_to_send" and ses.sent == []


def test_5_a_repeated_invoke_sends_once(env):
    add_match(env)
    first, ses = env["run"]()
    second, again = env["run"]()
    assert (first, second) == ("sent", "nothing_to_send") and len(ses.sent) == 1 and again.sent == []


# Events and logs ---------------------------------------------------------------------------------------------

@pytest.mark.parametrize("bad", [{"schemaVersion": 2}, {"mode": "hourly"}, {"generation": None}])
def test_unknown_events_fail_visibly(env, bad):
    event = {k: v for k, v in {**invoke(), **bad}.items() if v is not None}
    with pytest.raises(UnsupportedEvent):
        env["run"](event)


@pytest.mark.parametrize("event", [{"mode": "weekly"}, {"mode": "daily"}, {"schemaVersion": 1, "mode": "daily"}, []])
def test_lambda_handler_rejects_unknown_events(event):
    with pytest.raises(UnsupportedEvent):
        lambda_handler(event, None)


def test_logs_have_ids_and_no_address_or_posting_text(env):
    add_match(env)
    env["run"]()
    entries = [json.loads(line) for line in env["logs"]]
    assert [(e["sub"], e["postingKey"], e["generation"], e["outcome"]) for e in entries] == [(ALEX, KEY, 1, "sent")]
    text = " ".join(env["logs"])
    assert ADDRESS not in text and SNAPSHOT["title"] not in text and SNAPSHOT["company"] not in text


# Luke Campbell's PR #25 review: the SDK never retries an email send ---------------------------------

def _count_send_attempts(client):
    from botocore.awsrequest import AWSResponse

    class Raw:
        def stream(self, **_):
            yield (b"<ErrorResponse><Error><Type>Receiver</Type><Code>ServiceUnavailable</Code>"
                   b"<Message>try later</Message></Error></ErrorResponse>")

    attempts = []

    def unavailable(request, **_):
        attempts.append(request.url)
        return AWSResponse(request.url, 503, {}, Raw())

    client.meta.events.register("before-send.ses.SendRawEmail", unavailable)
    with pytest.raises(Exception):
        client.send_raw_email(RawMessage={"Data": b"x"})
    return len(attempts)


def test_ses_client_sends_each_email_once(monkeypatch):
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "testing")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "testing")
    from handler import ses_client
    assert _count_send_attempts(ses_client(region_name="us-east-1")) == 1
    assert _count_send_attempts(boto3.client("ses", region_name="us-east-1")) > 1  # the default would resend


def test_the_lambda_uses_the_single_attempt_client(monkeypatch):
    import handler
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "testing")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "testing")
    monkeypatch.setenv("AWS_DEFAULT_REGION", "us-east-1")
    for name, value in (("TABLE_NAME", "t"), ("RESUMES_BUCKET", "b"), ("SES_SENDER_ADDRESS", "froop@example.com")):
        monkeypatch.setenv(name, value)
    assert handler._from_env()["ses"].meta.config.retries["total_max_attempts"] == 1


# OPS-T08 (OPS-Q15): logs and the EmailsSent metric go through libs/froop_logging --------------------------

def _metrics(capsys):
    lines = [json.loads(line) for line in capsys.readouterr().out.splitlines() if line.strip()]
    return [line for line in lines if "_aws" in line]


def test_a_sent_email_emits_emails_sent_once(env, capsys):
    add_match(env)
    capsys.readouterr()
    env["run"]()
    env["run"]()  # a repeated invoke sends nothing and counts nothing
    metrics = _metrics(capsys)
    assert [m.get("EmailsSent") for m in metrics] == [1]
    assert metrics[0]["_aws"]["CloudWatchMetrics"][0]["Namespace"] == "Froop/Delivery"
    entry = json.loads(env["logs"][0])
    assert (entry["service"], entry["level"], entry["mode"], entry["outcome"]) == ("notifier", "INFO", "instant", "sent")
