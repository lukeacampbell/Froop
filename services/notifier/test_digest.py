"""DEL-T06: digest schedules and digest emails. One test group per acceptance criterion (moto; no real AWS)."""
import base64
import email
import json
from datetime import datetime, timedelta, timezone
from email import policy
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import boto3
import pytest
from froop_logging import Logger
from botocore.exceptions import ClientError
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa
from moto import mock_aws

import froop_keys
import handler
from digest import buckets, run_digest
from froop_keys.testing import create_table
from signing import ResumeLinkSigner

ALEX = "aaaaaaaa-0000-0000-0000-000000000001"
SAM = "bbbbbbbb-0000-0000-0000-000000000002"
ADDRESSES = {ALEX: "alex@example.edu", SAM: "sam@example.edu"}
SENDER = "froop@example.com"
DOMAIN = "d111111abcdef8.cloudfront.net"
SCHEDULES = Path(__file__).resolve().parents[2] / "infra" / "modules" / "resumes" / "digest_schedules.json"
DAILY_SEND = datetime(2027, 1, 15, 13, 0, tzinfo=timezone.utc)
HOURLY_SEND = datetime(2027, 1, 15, 15, 0, tzinfo=timezone.utc)
KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
PEM = KEY.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                        serialization.NoEncryption()).decode()


class Secrets:
    def __init__(self, value=PEM):
        self.value, self.reads = value, 0

    def get_secret_value(self, SecretId):
        self.reads += 1
        if self.value is None:
            raise ClientError({"Error": {"Code": "ResourceNotFoundException", "Message": "no value"}},
                              "GetSecretValue")
        return {"SecretString": self.value}


class Ses:
    def __init__(self, error=None):
        self.sent, self.error = [], error

    def send_raw_email(self, **kwargs):
        if self.error:
            raise ClientError({"Error": {"Code": "MessageRejected", "Message": self.error}}, "SendRawEmail")
        self.sent.append(kwargs)
        return {"MessageId": f"m{len(self.sent)}"}

    def emails(self):
        return [email.message_from_bytes(s["RawMessage"]["Data"], policy=policy.default) for s in self.sent]


@pytest.fixture
def env():
    with mock_aws():
        dynamo = boto3.resource("dynamodb", region_name="us-east-1")
        table = dynamo.Table(create_table(dynamo.meta.client))
        for sub, address in ADDRESSES.items():
            table.put_item(Item=froop_keys.check_item({**froop_keys.profile(sub), "itemType": "Profile", "sub": sub,
                                                       "email": address}))
        state = {"now": DAILY_SEND + timedelta(seconds=20), "logs": []}

        def run(mode="daily", scheduled=DAILY_SEND, ses=None, secrets=None):
            ses = ses or Ses()
            signer = ResumeLinkSigner(secrets or Secrets(), "arn:secret", "K2JCJMDEHXQW5F", DOMAIN, 7 * 86400,
                                      clock=lambda: state["now"])
            counts = run_digest(mode, scheduled, table=table, ses=ses, sender=SENDER, signer=signer, link_days=7,
                                clock=lambda: state["now"], log=Logger("notifier", out=state["logs"].append))
            return counts, ses
        yield {"table": table, "run": run, "state": state}


def snapshot(n):
    return {"title": f"Engineer {n}", "company": f"Company {n}", "location": "Remote",
            "applyUrl": f"https://jobicy.com/jobs/{n}", "attribution": "Jobicy", "description": "SECRET-DESCRIPTION"}


def add_match(env, n, sub=ALEX, mode="daily", created=DAILY_SEND - timedelta(hours=3), render="rendered",
              notify="pending", **extra):
    posting_key = f"jobicy.{n}"
    item = {**froop_keys.match(sub, posting_key), "itemType": "Match", "postingKey": posting_key, "generation": 1,
            "deliveryMode": mode, "renderStatus": render, "pdfKey": f"resume/{sub}/{posting_key}/g1.pdf",
            "postingSnapshot": snapshot(n), "createdAt": created.strftime("%Y-%m-%dT%H:%M:%SZ"),
            **froop_keys.digest_mark_gsi2(mode, created, sub, created.strftime("%Y-%m-%dT%H:%M:%SZ"), posting_key),
            **extra}
    if notify:
        item["notifyStatus"] = notify
    env["table"].put_item(Item=froop_keys.check_item(item))
    return posting_key


def match_of(env, posting_key, sub=ALEX):
    return env["table"].get_item(Key=froop_keys.match(sub, posting_key))["Item"]


def verify_link(url, now):
    """The link is a valid CloudFront canned-policy URL for the resume, signed by our key, valid 7 days."""
    parts = urlsplit(url)
    query = {k: v[0] for k, v in parse_qs(parts.query).items()}
    resource = f"{parts.scheme}://{parts.netloc}{parts.path}"
    policy_text = json.dumps({"Statement": [{"Resource": resource, "Condition": {
        "DateLessThan": {"AWS:EpochTime": int(query["Expires"])}}}]}, separators=(",", ":"))
    signature = base64.b64decode(query["Signature"].replace("-", "+").replace("_", "=").replace("~", "/"))
    KEY.public_key().verify(signature, policy_text.encode(), padding.PKCS1v15(), hashes.SHA1())
    assert query["Key-Pair-Id"] == "K2JCJMDEHXQW5F" and parts.netloc == DOMAIN
    assert int(query["Expires"]) == int((now + timedelta(days=7)).timestamp())
    return parts.path


# Criterion 1: two schedules, hourly at minute 0 and daily at 13:00 UTC ------------------------------------------

def test_1_two_schedules_trigger_the_notifier():
    schedules = {s["name"]: s for s in json.loads(SCHEDULES.read_text(encoding="utf-8"))}
    assert schedules["digest-hourly"]["schedule_expression"] == "cron(0 * * * ? *)"
    assert schedules["digest-daily"]["schedule_expression"] == "cron(0 13 * * ? *)"
    for name, mode in (("digest-hourly", "hourly"), ("digest-daily", "daily")):
        assert schedules[name]["schedule_expression_timezone"] == "UTC"
        assert schedules[name]["input"] == {"schemaVersion": 1, "mode": mode,
                                            "scheduledTime": "<aws.scheduler.scheduled-time>"}


def test_1_a_scheduled_event_runs_the_digest(env, monkeypatch):
    add_match(env, 1)
    ses = Ses()
    signer = ResumeLinkSigner(Secrets(), "arn", "K2JCJMDEHXQW5F", DOMAIN, 7 * 86400, clock=lambda: env["state"]["now"])
    monkeypatch.setattr(handler, "_digest_from_env", lambda: {
        "table": env["table"], "ses": ses, "sender": SENDER, "signer": signer, "link_days": 7,
        "clock": lambda: env["state"]["now"]})
    daily = json.loads(SCHEDULES.read_text(encoding="utf-8"))[1]["input"]
    event = json.loads(json.dumps(daily).replace("<aws.scheduler.scheduled-time>", "2027-01-15T13:00:00Z"))
    assert handler.lambda_handler(event, None)["sent"] == 1 and len(ses.sent) == 1


# Criterion 2: this send's bucket, plus the last 24 hourly or 7 daily ------------------------------------------------

def test_2_bucket_lists():
    assert buckets("daily", DAILY_SEND)[:2] == ["DIGEST#daily#2027-01-15", "DIGEST#daily#2027-01-14"]
    assert len(buckets("daily", DAILY_SEND)) == 8 and buckets("daily", DAILY_SEND)[-1] == "DIGEST#daily#2027-01-08"
    hourly = buckets("hourly", HOURLY_SEND)
    assert hourly[0] == "DIGEST#hourly#2027-01-15T15" and hourly[-1] == "DIGEST#hourly#2027-01-14T15"
    assert len(hourly) == 25
    # a delayed run still serves the window it was scheduled for
    assert buckets("daily", DAILY_SEND + timedelta(minutes=4))[0] == "DIGEST#daily#2027-01-15"


def test_2_missed_buckets_are_sent_and_older_ones_are_not(env):
    recent = add_match(env, 1, mode="hourly", created=HOURLY_SEND - timedelta(hours=3, minutes=30))
    ancient = add_match(env, 2, mode="hourly", created=HOURLY_SEND - timedelta(hours=30))
    env["state"]["now"] = HOURLY_SEND
    counts, ses = env["run"]("hourly", HOURLY_SEND)
    assert counts["sent"] == 1 and match_of(env, recent)["notifyStatus"] == "sent"
    assert match_of(env, ancient)["notifyStatus"] == "pending"


def test_2_a_daily_run_ignores_hourly_buckets(env):
    add_match(env, 1, mode="hourly", created=DAILY_SEND - timedelta(minutes=30))
    counts, ses = env["run"]()
    assert ses.sent == []


# Criterion 3: rendered matches go in one email per student, then are sent and unmarked ---------------------------------

def test_3_one_email_per_student_listing_each_match(env):
    a1, a2 = add_match(env, 1), add_match(env, 2, created=DAILY_SEND - timedelta(days=2))
    s1 = add_match(env, 3, sub=SAM)
    counts, ses = env["run"]()
    assert counts["sent"] == 3 and len(ses.sent) == 2
    by_address = {s["Destinations"][0]: m for s, m in zip(ses.sent, ses.emails())}
    alex = by_address[ADDRESSES[ALEX]]
    assert alex["From"] == SENDER and alex["Subject"] == "Froop: 2 new matches"
    text, page = alex.get_body(("plain",)).get_content(), alex.get_body(("html",)).get_content()
    for n in (1, 2):
        for field in ("title", "company", "location", "applyUrl"):
            assert snapshot(n)[field] in text and snapshot(n)[field] in page
    assert "SECRET-DESCRIPTION" not in text + page and "Engineer 3" not in text
    assert not list(alex.iter_attachments())
    for key, sub in ((a1, ALEX), (a2, ALEX), (s1, SAM)):
        m = match_of(env, key, sub)
        assert m["notifyStatus"] == "sent" and "GSI2PK" not in m and "GSI2SK" not in m


def test_3_each_match_has_a_signed_7_day_resume_link(env):
    add_match(env, 1)
    _, ses = env["run"]()
    text = ses.emails()[0].get_body(("plain",)).get_content()
    url = next(line.split(": ", 1)[1] for line in text.splitlines() if "Your tailored resume:" in line)
    assert verify_link(url, env["state"]["now"]) == f"/resume/{ALEX}/jobicy.1/g1.pdf"


def test_3_the_signing_key_is_read_once_per_instance():
    secrets = Secrets()
    signer = ResumeLinkSigner(secrets, "arn", "K", DOMAIN, 60)
    signer.sign("resume/a/b/g1.pdf")
    signer.sign("resume/a/c/g1.pdf")
    assert secrets.reads == 1
    with pytest.raises(ValueError):
        signer.sign("uploads/a/doc.tex")


def test_3_a_missing_signing_key_fails_those_matches_and_is_not_cached(env):
    key = add_match(env, 1)
    secrets = Secrets(value=None)
    counts, ses = env["run"](secrets=secrets)
    m = match_of(env, key)
    assert ses.sent == [] and (m["notifyStatus"], m["notifyReason"]) == ("failed", "signing_key_unavailable")
    assert "GSI2PK" not in m
    signer = ResumeLinkSigner(secrets, "arn", "K", DOMAIN, 60)
    for _ in range(2):
        with pytest.raises(Exception):
            signer.sign("resume/a/b/g1.pdf")
    assert secrets.reads == 3  # every attempt reads again


def test_3_an_unverified_recipient_fails_with_the_reason(env):
    key = add_match(env, 1)
    error = f"Email address is not verified. The following identities failed the check: {ADDRESSES[ALEX]}"
    env["run"](ses=Ses(error=error))
    m = match_of(env, key)
    assert (m["notifyStatus"], m["notifyReason"]) == ("failed", "recipient_not_verified") and "GSI2PK" not in m


def test_3_no_profile_address_fails_without_sending(env):
    env["table"].delete_item(Key=froop_keys.profile(ALEX))
    key = add_match(env, 1)
    _, ses = env["run"]()
    assert ses.sent == [] and match_of(env, key)["notifyReason"] == "no_email_address"


# Criterion 4: pending matches move to the next send's bucket -------------------------------------------------------------

def test_4_pending_renders_move_to_the_next_bucket(env):
    key = add_match(env, 1, render="pending")
    counts, ses = env["run"]()
    m = match_of(env, key)
    assert ses.sent == [] and counts["moved"] == 1
    assert m["GSI2PK"] == "DIGEST#daily#2027-01-16" and m["GSI2SK"].startswith(f"{ALEX}#")


def test_4_an_hourly_pending_match_moves_one_hour(env):
    key = add_match(env, 1, mode="hourly", created=HOURLY_SEND - timedelta(minutes=10))
    env["table"].update_item(Key=froop_keys.match(ALEX, key), UpdateExpression="SET renderStatus = :p",
                             ExpressionAttributeValues={":p": "pending"})
    env["run"]("hourly", HOURLY_SEND)
    assert match_of(env, key)["GSI2PK"] == "DIGEST#hourly#2027-01-15T16"


# Criterion 5: skipped and failed matches lose the mark, no email ---------------------------------------------------------

@pytest.mark.parametrize("state", [{"render": "skipped"}, {"render": "failed"}, {"notify": "sent"},
                                   {"notify": "failed"}])
def test_5_unsendable_matches_are_unmarked_without_email(env, state):
    key = add_match(env, 1, **state)
    counts, ses = env["run"]()
    m = match_of(env, key)
    assert ses.sent == [] and "GSI2PK" not in m and "GSI2SK" not in m and counts["unmarked"] == 1


# Criterion 6: a repeated run sends nothing twice ----------------------------------------------------------------------------

def test_6_a_repeated_run_sends_nothing(env):
    add_match(env, 1)
    add_match(env, 2, sub=SAM)
    first, ses1 = env["run"]()
    second, ses2 = env["run"]()
    assert len(ses1.sent) == 2 and ses2.sent == [] and second.get("sent", 0) == 0


def test_6_two_runs_racing_send_each_match_once(env):
    key = add_match(env, 1)
    client = env["table"].meta.client
    real_transact = client.transact_write_items

    def other_run_claims_first(**kwargs):  # the other run wins the pending -> sending write
        client.transact_write_items = real_transact
        env["table"].update_item(Key=froop_keys.match(ALEX, key), UpdateExpression="SET notifyStatus = :s",
                                 ExpressionAttributeValues={":s": "sending"})
        return real_transact(**kwargs)

    client.transact_write_items = other_run_claims_first
    try:
        counts, ses = env["run"]()
    finally:
        client.transact_write_items = real_transact
    assert ses.sent == [] and counts["lost_claim"] == 1


def test_6_overlapping_runs_never_split_a_students_digest(env):
    """Luke Campbell's PR #26 review: run B started after run A had claimed some of a
    student's matches, and each run emailed part of the digest."""
    keys = [add_match(env, n) for n in (1, 2, 3)]
    table, client = env["table"], env["table"].meta.client
    real_update, real_transact = table.update_item, client.transact_write_items
    other = {"ses": Ses(), "ran": False}

    def then_run_b():
        if not other["ran"]:
            other["ran"] = True
            table.update_item, client.transact_write_items = real_update, real_transact
            env["run"](ses=other["ses"])

    def update(**kwargs):  # a claim written one match at a time
        result = real_update(**kwargs)
        if kwargs.get("ExpressionAttributeValues", {}).get(":to") == "sending":
            then_run_b()
        return result

    def transact(**kwargs):  # a claim written for the whole email at once
        result = real_transact(**kwargs)
        then_run_b()
        return result

    table.update_item, client.transact_write_items = update, transact
    try:
        _, ses = env["run"]()
    finally:
        table.update_item, client.transact_write_items = real_update, real_transact
    emails = ses.sent + other["ses"].sent
    assert len(emails) == 1  # one digest, never two partial ones
    body = emails[0]["RawMessage"]["Data"]
    assert all(f"Engineer {n}".encode() in body for n in (1, 2, 3))
    assert all(match_of(env, k)["notifyStatus"] == "sent" for k in keys)


def test_6_at_most_99_matches_go_in_one_email(env, monkeypatch):
    import digest
    assert digest.MAX_PER_EMAIL == 99  # plus the DigestSend item: one 100-item transaction
    monkeypatch.setattr(digest, "MAX_PER_EMAIL", 2)
    keys = [add_match(env, n, created=DAILY_SEND - timedelta(hours=10 - n)) for n in (1, 2, 3)]
    counts, ses = env["run"]()
    assert len(ses.sent) == 1 and counts["sent"] == 2 and counts["next_send"] == 1
    assert [match_of(env, k)["notifyStatus"] for k in keys] == ["sent", "sent", "pending"]  # oldest first
    counts, ses = env["run"]()  # a retry of the same window finds only the overflow: still one email per window
    assert ses.sent == [] and counts["lost_claim"] == 1
    env["state"]["now"] = DAILY_SEND + timedelta(days=1, seconds=20)
    counts, ses = env["run"](scheduled=DAILY_SEND + timedelta(days=1))  # the next send picks it up
    assert len(ses.sent) == 1 and counts["sent"] == 1 and match_of(env, keys[2])["notifyStatus"] == "sent"


# One email per student, mode, and window, even when two runs select different matches (DEL-027,
# Luke Campbell's second PR #26 review): the index lags, or a match renders after the first run.

def test_6_runs_with_disjoint_selections_send_one_email_per_window(env, monkeypatch):
    import digest
    first, second = add_match(env, 1), add_match(env, 2)
    client, real_transact, real_query = env["table"].meta.client, env["table"].meta.client.transact_write_items, digest._query
    other = {"ses": Ses(), "ran": False}

    def lagging_index_misses(key):
        return lambda table, bucket: (k for k in real_query(table, bucket) if not k["SK"].endswith(key))

    def run_b_first(**kwargs):  # run A sees only match 1; before it claims, run B (seeing only match 2) runs
        if not other["ran"]:
            other["ran"] = True
            client.transact_write_items = real_transact
            monkeypatch.setattr(digest, "_query", lagging_index_misses(first))
            env["run"](ses=other["ses"])
        return real_transact(**kwargs)

    monkeypatch.setattr(digest, "_query", lagging_index_misses(second))
    client.transact_write_items = run_b_first
    try:
        counts, ses = env["run"]()
    finally:
        client.transact_write_items = real_transact
    assert len(ses.sent) + len(other["ses"].sent) == 1 and counts["lost_claim"] == 1
    assert (match_of(env, second)["notifyStatus"], match_of(env, first)["notifyStatus"]) == ("sent", "pending")

    monkeypatch.setattr(digest, "_query", real_query)
    env["state"]["now"] = DAILY_SEND + timedelta(days=1, seconds=20)
    counts, ses = env["run"](scheduled=DAILY_SEND + timedelta(days=1))  # the one that lost goes next send
    assert len(ses.sent) == 1 and match_of(env, first)["notifyStatus"] == "sent"


def test_6_a_match_rendered_after_the_windows_email_waits_for_the_next_send(env):
    add_match(env, 1)
    _, ses = env["run"]()
    late = add_match(env, 2)  # rendered after the run, still in this window's bucket
    counts, again = env["run"]()  # a retry of the same window
    assert len(ses.sent) == 1 and again.sent == [] and match_of(env, late)["notifyStatus"] == "pending"
    env["state"]["now"] = DAILY_SEND + timedelta(days=1, seconds=20)
    _, later = env["run"](scheduled=DAILY_SEND + timedelta(days=1))
    assert len(later.sent) == 1 and match_of(env, late)["notifyStatus"] == "sent"


def cancelled(*codes):
    return ClientError({"Error": {"Code": "TransactionCanceledException", "Message": "Transaction cancelled"},
                        "CancellationReasons": [{"Code": c} for c in codes]}, "TransactWriteItems")


@pytest.mark.parametrize("codes", [("None", "ThrottlingError"), ("ProvisionedThroughputExceeded", "None"),
                                   ("ValidationError", "None"), ("None", "TransactionConflict"),
                                   ("ConditionalCheckFailed", "ThrottlingError")])
def test_6_an_operational_cancellation_fails_the_run_so_it_is_retried(env, codes):
    """Luke Campbell's third PR #26 review: only a failed condition is a lost claim."""
    key = add_match(env, 1)
    client, real_transact = env["table"].meta.client, env["table"].meta.client.transact_write_items

    def fail(**kwargs):
        raise cancelled(*codes)

    client.transact_write_items = fail
    try:
        with pytest.raises(ClientError):
            env["run"]()
    finally:
        client.transact_write_items = real_transact
    assert match_of(env, key)["notifyStatus"] == "pending"  # nothing claimed, nothing sent
    assert "Item" not in env["table"].get_item(Key=froop_keys.digest_send(ALEX, "daily", "2027-01-15"))
    counts, ses = env["run"]()  # the schedule's retry sends it
    assert len(ses.sent) == 1 and counts["sent"] == 1 and counts.get("lost_claim", 0) == 0


def test_6_a_genuine_conditional_loss_is_a_lost_claim(env):
    """The window was already claimed (moto's own TransactionCanceledException: ConditionalCheckFailed)."""
    env["table"].put_item(Item=froop_keys.check_item({**froop_keys.digest_send(ALEX, "daily", "2027-01-15"),
                                                      "itemType": "DigestSend"}))
    key = add_match(env, 1)
    counts, ses = env["run"]()
    assert ses.sent == [] and counts["lost_claim"] == 1 and match_of(env, key)["notifyStatus"] == "pending"


def test_6_a_lost_claim_needs_a_failed_condition():
    import digest
    assert digest._lost_to_another_run(cancelled("ConditionalCheckFailed", "None"))
    assert not digest._lost_to_another_run(cancelled("None", "None"))
    assert not digest._lost_to_another_run(ClientError({"Error": {"Code": "TransactionConflictException"}},
                                                      "TransactWriteItems"))


def test_6_the_window_claim_is_kept_8_days_then_expires(env):
    add_match(env, 1)
    add_match(env, 2, sub=SAM, mode="hourly", created=HOURLY_SEND - timedelta(minutes=30))
    env["run"]()
    env["state"]["now"] = HOURLY_SEND + timedelta(seconds=20)
    env["run"](mode="hourly", scheduled=HOURLY_SEND)
    daily = env["table"].get_item(Key=froop_keys.digest_send(ALEX, "daily", "2027-01-15"))["Item"]
    hourly = env["table"].get_item(Key=froop_keys.digest_send(SAM, "hourly", "2027-01-15T15"))["Item"]
    assert (daily["itemType"], daily["mode"], daily["window"], int(daily["matches"])) == ("DigestSend", "daily", "2027-01-15", 1)
    assert int(daily["expiresAt"]) == int((DAILY_SEND + timedelta(days=8)).timestamp())
    assert hourly["window"] == "2027-01-15T15" and int(hourly["expiresAt"]) == int((HOURLY_SEND + timedelta(days=8)).timestamp())


# Criterion 7: stuck in `sending` over 15 minutes -> failed, unmarked, not sent ------------------------------------------------

def test_7_a_stuck_match_is_failed_and_not_sent(env):
    key = add_match(env, 1, notify="sending", sendingSince="2027-01-15T12:40:00Z")
    counts, ses = env["run"]()
    m = match_of(env, key)
    assert ses.sent == [] and counts["stuck_failed"] == 1
    assert (m["notifyStatus"], m["notifyReason"]) == ("failed", "stuck_sending") and "GSI2PK" not in m


def test_7_a_recent_send_is_left_alone(env):
    key = add_match(env, 1, notify="sending", sendingSince="2027-01-15T12:50:00Z")
    counts, ses = env["run"]()
    m = match_of(env, key)
    assert ses.sent == [] and m["notifyStatus"] == "sending" and m["GSI2PK"] == "DIGEST#daily#2027-01-15"


# Logs ---------------------------------------------------------------------------------------------------------------------------

def test_logs_have_ids_and_counts_only(env):
    add_match(env, 1)
    env["run"]()
    text = " ".join(env["state"]["logs"])
    assert ADDRESSES[ALEX] not in text and "Engineer 1" not in text and "Signature" not in text
    assert any(json.loads(line).get("outcome") == "digest_run" for line in env["state"]["logs"])


# OPS-T08 (OPS-Q15): logs and the EmailsSent metric go through libs/froop_logging --------------------------

def test_a_digest_counts_one_email_per_student(env, capsys):
    add_match(env, 1)
    add_match(env, 2)
    capsys.readouterr()
    env["run"]()
    lines = [json.loads(line) for line in capsys.readouterr().out.splitlines() if line.strip()]
    assert [m["EmailsSent"] for m in lines if "_aws" in m] == [1]
    entries = [json.loads(line) for line in env["state"]["logs"]]
    assert {e["service"] for e in entries} == {"notifier"}
    assert [e["matches"] for e in entries if e["outcome"] == "digest_sent"] == [2]
