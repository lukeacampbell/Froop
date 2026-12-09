"""OPS-T14: the dev smoke script, run against moto and fakes (criterion 7: no AWS, network or Docker)."""
import io
import json
import re
import urllib.parse
from datetime import datetime, timezone

import boto3
import pytest
from moto import mock_aws

import smoke_dev as sd
from froop_keys import (
    JOBICY_SOURCE_ID, match, platform_cost_day, platform_cost_hour, posting, recent_postings_gsi1, user_pk, utc_date,
    utc_hour, work,
)
from froop_keys.testing import create_table

R = "us-east-1"
NOW = 1_796_700_000
EMAIL = "smoke-canary@example.edu"
SUB = "11111111-2222-3333-4444-555555555555"
PASSWORD_SEEN = []
ONE_PAGE = b"%PDF-1.5\n1 0 obj << /Type /Pages /Kids [2 0 R] /Count 1 >> endobj\n2 0 obj << /Type /Page >> endobj"


def test_pdf_pages_counts_the_page_tree():
    assert sd.pdf_pages(ONE_PAGE) == 1
    assert sd.pdf_pages(b"%PDF-1.4 /Type /Page /Type /Page") == 2
    with pytest.raises(sd.StepFailed):
        sd.pdf_pages(b"<html>")


def test_multipart_puts_the_policy_fields_before_the_file():
    body, ctype = sd.multipart({"key": "uploads/x/y.tex", "policy": "p"}, "file", "r.tex", b"\\section{A}")
    boundary = ctype.split("boundary=")[1]
    assert body.index(b'name="key"') < body.index(b'name="policy"') < body.index(b'name="file"')
    assert body.endswith(f"--{boundary}--\r\n".encode())


class FakeIdp:
    def __init__(self):
        self.users, self.deleted = {}, []

    def admin_create_user(self, UserPoolId, Username, **kw):
        PASSWORD_SEEN.append(kw["TemporaryPassword"])
        self.users[Username] = None
        return {"User": {"Username": SUB, "Attributes": [{"Name": "sub", "Value": SUB}]}}

    def admin_set_user_password(self, Password, Permanent, **kw):
        assert Permanent
        PASSWORD_SEEN.append(Password)
        self.password = Password

    def admin_delete_user(self, UserPoolId, Username):
        self.deleted.append(Username)


class FakeLambda:
    def __init__(self, dev):
        self.dev, self.invokes, self.digests = dev, 0, []

    def invoke(self, FunctionName, Payload):
        if FunctionName == "froop-dev-notifier":
            event = json.loads(Payload)
            self.digests.append(event)
            assert event == {"schemaVersion": 1, "mode": "daily", "scheduledTime": "2026-12-09T13:00:00Z"}
            first = len(self.digests) == 1
            if first:
                self.dev.set_match(notifyStatus="sent")
            return {"Payload": io.BytesIO(json.dumps({"sent": 1} if first else {}).encode())}
        assert FunctionName == "froop-dev-matcher" and json.loads(Payload)["task"] == "matcher_recovery"
        self.invokes += 1
        if self.invokes == 2:
            self.dev.create_match()
        if self.invokes == 3:  # the regeneration's recovery invoke resends the unsent command
            assert self.dev.regen_requests, "recovery for the regeneration ran before the request"
        return {"Payload": io.BytesIO(json.dumps({"status": "complete", "pages": 5}).encode())}


class FakeDev:
    """The hosted UI, the API, the presigned upload and CloudFront, over moto's table and buckets."""

    def __init__(self, aws, dev, *, regeneration_works=True):
        self.aws, self.dev, self.regeneration_works = aws, dev, regeneration_works
        self.calls, self.uploaded, self.regen_requests, self.match_polls = [], False, {}, 0

    def put(self, item):
        self.aws["dynamodb"].put_item(TableName=self.dev.table, Item={k: ({"N": str(v)} if isinstance(v, int) else {"S": v})
                                                                     for k, v in item.items()})

    def create_match(self):
        self.put({**match(SUB, "jobicy.42"), "itemType": "Match", "generation": 1, "renderStatus": "rendered",
                  "notifyStatus": "pending", "GSI2PK": "DIGEST#daily#2026-12-09", "GSI2SK": "2026-12-08#x"})
        self.put({**work(SUB, "new:jobicy.42"), "itemType": "Work", "workType": "new_match", "workId": "new:jobicy.42",
                  "postingKey": "jobicy.42", "state": "complete"})
        for gen in (1, 2):  # the Renderer writes each generation's PDF
            self.aws["s3"].put_object(Bucket=self.dev.resumes_bucket, Key=f"resume/{SUB}/jobicy.42/{gen}.pdf",
                                      Body=ONE_PAGE)

    def set_match(self, **fields):
        key = {k: {"S": v} for k, v in match(SUB, "jobicy.42").items() if k in ("PK", "SK")}
        item = self.aws["dynamodb"].get_item(TableName=self.dev.table, Key=key)["Item"]
        item.update({k: {"S": v} for k, v in fields.items()})
        self.aws["dynamodb"].put_item(TableName=self.dev.table, Item=item)

    def __call__(self, method, url, headers=None, body=None):
        self.calls.append((method, url, headers or {}, body))
        parsed = urllib.parse.urlparse(url)
        if parsed.netloc == "auth.example":
            return self.hosted_ui(method, parsed, body)
        if parsed.netloc == "upload.example":
            assert b'name="file"' in body
            self.uploaded = True
            self.put({"PK": user_pk(SUB), "SK": "UPLOAD#doc1", "itemType": "Upload"})
            self.aws["s3"].put_object(Bucket=self.dev.uploads_bucket, Key=f"uploads/{SUB}/doc1.tex", Body=b"x")
            return sd.Response(204, {}, b"")
        if parsed.netloc == "cdn.example":
            return sd.Response(200, {}, ONE_PAGE) if parsed.query else sd.Response(403, {}, b"")
        assert headers["Authorization"] == "Bearer access-token"
        return self.route(method, parsed.path, headers, body)

    def hosted_ui(self, method, parsed, body):
        if parsed.path == "/oauth2/authorize":
            return sd.Response(302, {"location": "/login?" + parsed.query}, b"")
        if parsed.path == "/login" and method == "GET":
            return sd.Response(200, {}, b'<input type="hidden" name="_csrf" value="csrf-1"/>')
        if parsed.path == "/login":
            form = urllib.parse.parse_qs(body.decode())
            assert form["_csrf"] == ["csrf-1"] and form["username"] == [EMAIL]
            return sd.Response(302, {"location": "https://dash.example/?code=c0de"}, b"")
        form = urllib.parse.parse_qs(body.decode())
        assert form["grant_type"] == ["authorization_code"] and form["code_verifier"]
        return sd.Response(200, {}, json.dumps({"access_token": "access-token", "id_token": "id"}).encode())

    def route(self, method, path, headers, body):
        ok = lambda data, status=200: sd.Response(status, {}, json.dumps(data).encode())  # noqa: E731
        if path == "/me":
            if method == "PUT":
                assert json.loads(body)["titleIncludes"] == ["software engineer"]
                self.put({"PK": user_pk(SUB), "SK": "SETTINGS", "itemType": "Settings"})
            return ok({"profile": {"email": EMAIL}, "settings": {}})
        if path == "/uploads":
            return ok({"docId": "doc1", "upload": {"url": "https://upload.example/", "fields": {"key": "k"}}})
        if path == "/experience":
            if method == "DELETE":
                self.uploaded = False
                return sd.Response(204, {}, b"")
            return ok({"status": "parsed", "bank": {"sections": {}}} if self.uploaded else {"status": "none"})
        if path == f"/subscriptions/{JOBICY_SOURCE_ID}":
            self.put({"PK": user_pk(SUB), "SK": f"SUB#{JOBICY_SOURCE_ID}", "itemType": "Subscription"})
            return sd.Response(201, {}, b"")
        if path == "/matches":
            items = [{"postingKey": "jobicy.42", "renderStatus": "rendered"}] if self.has_match() else []
            return ok({"items": items})
        if path == "/matches/jobicy.42/regenerate":
            key = headers["Idempotency-Key"]
            self.regen_requests.setdefault(key, f"req-{len(self.regen_requests)}")
            return ok({"requestId": self.regen_requests[key]}, 202)
        if path == "/matches/jobicy.42":
            regenerated = bool(self.regen_requests) and self.regeneration_works
            if self.regen_requests:
                self.match_polls += 1
            done = regenerated and self.match_polls > 1
            link = lambda g: {"generation": g, "url": f"https://cdn.example/{g}.pdf?Signature=s", "expiresAt": "x"}  # noqa: E731
            return ok({"postingKey": "jobicy.42", "renderStatus": "rendered", "notifyStatus": "pending",
                       "resume": link(2 if done else 1), "earlierResumes": [link(1)] if done else [],
                       "regenerating": bool(self.regen_requests) and not done})
        raise AssertionError(f"unexpected {method} {path}")

    def has_match(self):
        return "Item" in self.aws["dynamodb"].get_item(TableName=self.dev.table,
                                                       Key={k: {"S": v} for k, v in match(SUB, "jobicy.42").items()})


class Sqs:
    """moto's SQS plus message-move tasks: a move empties the DLQ into the source queue, where the
    Matcher (simulated) acknowledges the duplicate reference, and records what it moved."""

    def __init__(self, client):
        self.client, self.moved, self.tasks = client, [], []

    def __getattr__(self, name):
        return getattr(self.client, name)

    def _url(self, arn):
        return self.client.get_queue_url(QueueName=arn.rsplit(":", 1)[1])["QueueUrl"]

    def start_message_move_task(self, SourceArn, DestinationArn):
        moved = 0
        for msg in self.client.receive_message(QueueUrl=self._url(SourceArn), MaxNumberOfMessages=10).get("Messages", []):
            self.moved.append((DestinationArn.rsplit(":", 1)[1], json.loads(msg["Body"])))
            self.client.delete_message(QueueUrl=self._url(SourceArn), ReceiptHandle=msg["ReceiptHandle"])
            moved += 1
        handle = f"t{len(self.tasks)}"
        # As SQS reports it: a finished task has no TaskHandle, only its start time.
        self.tasks.insert(0, {"Status": "COMPLETED", "StartedTimestamp": 1000 + len(self.tasks),
                              "ApproximateNumberOfMessagesMoved": moved})
        return {"TaskHandle": handle}

    def list_message_move_tasks(self, SourceArn, MaxResults):
        return {"Results": self.tasks[:MaxResults]}


class Clock:
    def __init__(self):
        self.now = NOW

    def __call__(self):
        return self.now

    def sleep(self, seconds):
        self.now += seconds


@pytest.fixture
def world():
    with mock_aws():
        ddb = boto3.client("dynamodb", region_name=R)
        create_table(ddb, "froop-dev")
        s3, sqs = boto3.client("s3", region_name=R), Sqs(boto3.client("sqs", region_name=R))
        for bucket in ("froop-dev-uploads", "froop-dev-resumes"):
            s3.create_bucket(Bucket=bucket)
            s3.put_bucket_versioning(Bucket=bucket, VersioningConfiguration={"Status": "Enabled"})
        queues = {n: sqs.create_queue(QueueName=f"froop-dev-{n}")["QueueUrl"]
                  for n in ("match", "match-dlq", "render", "render-dlq", "parser-dlq")}
        dev = sd.Dev(table="froop-dev", uploads_bucket="froop-dev-uploads", resumes_bucket="froop-dev-resumes",
                     pool_id="pool", client_id="client", domain_url="https://auth.example",
                     redirect_uri="https://dash.example/", api_url="https://api.example", email=EMAIL,
                     cap_hour=5_000_000, cap_day=1_500_000, queues=queues)
        aws = {"dynamodb": ddb, "s3": s3, "sqs": sqs, "cognito-idp": FakeIdp()}
        fake = FakeDev(aws, dev)
        aws["lambda"] = FakeLambda(fake)
        item = {**posting("jobicy.42"), **recent_postings_gsi1(JOBICY_SOURCE_ID, "2026-12-08T10:00:00Z", "jobicy.42"),
                "itemType": "Posting", "title": "Software  Engineer", "availability": "advertised",
                "expiresAt": NOW + 86400}
        fake.put(item)
        yield aws, dev, fake


def size_report(over=0, postings=362):
    return {"limits": {"input": 48000, "output": 4096, "overhead": 1000, "ranker": "lexical"},
            "postings": postings, "overLimit": over, "rate": over / postings if postings else 0.0,
            "recordedByReason": {}, "recordedSizeRejections": 0}


def run(aws, dev, fake, **kw):
    lines, clock = [], Clock()
    kw.setdefault("size_check", lambda smoke: size_report())
    kw.setdefault("browser", lambda url, user, password, posting_key: "6 screens with no console error")
    smoke = sd.Smoke(aws, fake, dev, out=lines.append, sleep=clock.sleep, clock=clock, **kw)
    return smoke.run(), lines, smoke


def test_ops_t14_criteria_1_and_4_every_step_passes_and_prints_one_line_each(world):
    aws, dev, fake = world
    ok, lines, _ = run(aws, dev, fake)
    assert ok, lines
    assert [line.split(" ", 1)[0] for line in lines] == ["PASS"] * 15
    assert any("two invokes complete" in line for line in lines)
    assert any("generation 1 -> 2, request released, earlier PDF kept, no email" in line for line in lines)
    assert any("one page; unsigned URL refused (403)" in line for line in lines)


def test_ops_t14_criterion_4_one_digest_send_and_one_redrive_without_a_duplicate(world):
    aws, dev, fake = world
    ok, lines, _ = run(aws, dev, fake)
    assert ok, lines
    assert len(aws["lambda"].digests) == 2
    assert "PASS daily digest sends once (SYS-TC-07, AWS-42): one digest sent, a repeat sent nothing, match is sent" in lines
    assert aws["sqs"].moved == [("froop-dev-match", {"schemaVersion": 1, "sub": SUB, "workId": "new:jobicy.42"})]
    assert any(line.startswith("PASS DLQ redrive without a duplicate") for line in lines)


def test_ops_t14_criterion_4_the_digest_is_skipped_when_another_student_shares_the_window(world):
    aws, dev, fake = world
    fake.put({**match("someone-else", "jobicy.7"), "itemType": "Match", "notifyStatus": "pending",
              "GSI2PK": "DIGEST#daily#2026-12-09", "GSI2SK": "2026-12-08#y"})
    ok, lines, _ = run(aws, dev, fake)
    assert ok, lines
    assert aws["lambda"].digests == []
    assert ("SKIP daily digest sends once (SYS-TC-07, AWS-42): 1 other matches share this daily window; "
            "not invoking the digest") in lines


def test_ops_t14_criterion_4_the_redrive_never_moves_someone_elses_dead_letter(world):
    aws, dev, fake = world
    smoke = sd.Smoke(aws, fake, dev, out=lambda line: None)
    smoke.sub, smoke.posting_key = SUB, "jobicy.42"
    aws["sqs"].send_message(QueueUrl=dev.queues["match-dlq"], MessageBody="{}")
    with pytest.raises(sd.StepSkipped):
        smoke.redrive()
    assert aws["sqs"].moved == []


def _empty_moves(sqs, count):
    """The first `count` move tasks complete having moved nothing (SQS had not counted the message)."""
    original = sqs.start_message_move_task

    def move(SourceArn, DestinationArn):
        if len(sqs.tasks) < count:
            sqs.tasks.insert(0, {"Status": "COMPLETED", "StartedTimestamp": 1000 + len(sqs.tasks),
                                 "ApproximateNumberOfMessagesMoved": 0})
            return {"TaskHandle": f"empty{len(sqs.tasks)}"}
        return original(SourceArn, DestinationArn)
    sqs.start_message_move_task = move


def test_ops_t14_criterion_4_an_empty_move_is_retried_and_the_redrive_passes(world):
    # Live lesson (2026-12-08, 2026-12-09): a task started before SQS counted the message moved 0.
    aws, dev, fake = world
    smoke = sd.Smoke(aws, fake, dev, out=lambda line: None)
    fake.create_match()
    smoke.sub, smoke.posting_key = SUB, "jobicy.42"
    _empty_moves(aws["sqs"], sd.REDRIVE_ATTEMPTS - 1)
    assert smoke.redrive().startswith("duplicate reference moved back")
    assert len(aws["sqs"].moved) == 1 and len(aws["sqs"].tasks) == sd.REDRIVE_ATTEMPTS


def test_ops_t14_criterion_4_moves_that_never_move_fail_and_leave_no_dead_letter(world):
    aws, dev, fake = world
    smoke = sd.Smoke(aws, fake, dev, out=lambda line: None)
    fake.create_match()
    smoke.sub, smoke.posting_key = SUB, "jobicy.42"
    _empty_moves(aws["sqs"], sd.REDRIVE_ATTEMPTS)
    with pytest.raises(sd.StepFailed, match="the move task moved no message"):
        smoke.redrive()
    assert smoke._depth(dev.queues["match-dlq"]) == 0 and aws["sqs"].moved == []


def test_ops_t14_criteria_1_and_2_output_holds_no_email_token_or_password(world):
    aws, dev, fake = world
    PASSWORD_SEEN.clear()
    ok, lines, _ = run(aws, dev, fake)
    text = "\n".join(lines) + repr(dev)
    for secret in (EMAIL, "access-token", "csrf-1", "c0de", *PASSWORD_SEEN):
        assert secret not in text
    assert not re.search(r"\b\d{12}\b", text)  # no account ID


def test_ops_t14_criterion_2_the_password_lives_only_in_memory_and_the_user_is_deleted(world):
    aws, dev, fake = world
    PASSWORD_SEEN.clear()
    run(aws, dev, fake)
    temp, permanent = PASSWORD_SEEN
    assert temp == permanent and len(permanent) > 20
    assert aws["cognito-idp"].deleted == [SUB]
    login = next(c for c in fake.calls if c[1].startswith("https://auth.example/login") and c[0] == "POST")
    assert b"password=" in login[3]


def test_ops_t14_criterion_2_the_user_is_deleted_even_when_a_step_fails(world):
    aws, dev, fake = world
    fake.regeneration_works = False
    ok, lines, _ = run(aws, dev, fake, timeouts={"regenerate": 30})
    assert not ok
    assert "FAIL regeneration (SYS-TC-09, JDM-T09): timed out waiting for the regenerated resume" in lines
    assert lines[-1].startswith("PASS cleanup")
    assert aws["cognito-idp"].deleted == [SUB]


def test_ops_t14_criterion_3_uses_the_synthetic_sample_and_the_configured_address(world):
    aws, dev, fake = world
    run(aws, dev, fake)
    upload = next(c for c in fake.calls if c[1].startswith("https://upload.example"))
    assert sd.SAMPLE.name == "clean.tex" and sd.SAMPLE.read_bytes() in upload[3]
    assert sd.SAMPLE.parent.name == "samples"  # EB-T08's synthetic resumes, no real data


def test_ops_t14_criterion_5_stops_before_creating_anything_when_headroom_is_low(world):
    aws, dev, fake = world
    now = datetime.fromtimestamp(NOW, timezone.utc)
    key = platform_cost_day(utc_date(now))
    aws["dynamodb"].put_item(TableName=dev.table, Item={**{k: {"S": v} for k, v in key.items()},
                                                        "reservedMicroUsd": {"N": "1450000"}})
    ok, lines, _ = run(aws, dev, fake)
    assert not ok
    assert lines == ["FAIL preflight: Bedrock cap headroom: Bedrock cap headroom 50000 micro-USD is below 100000; "
                     "not starting", "PASS cleanup: nothing left under the student (criterion 6): nothing was created"]
    assert aws["cognito-idp"].users == {} and fake.calls == []
    assert platform_cost_hour(utc_hour(now))  # the hourly window is read as well


def test_ops_t14_criterion_5_never_touches_a_schedule():
    source = sd.Path(sd.__file__).read_text(encoding="utf-8")
    assert "scheduler" not in source.replace("schedule variable", "") and "schedule_enabled" not in source
    assert "scheduler" not in {"cognito-idp", "lambda", "sqs", "dynamodb", "s3", "apigatewayv2"}


def test_ops_t14_criterion_6_cleanup_removes_items_objects_and_versions(world):
    aws, dev, fake = world
    ok, _, _ = run(aws, dev, fake)
    assert ok
    rows = aws["dynamodb"].query(TableName=dev.table, KeyConditionExpression="PK = :pk",
                                 ExpressionAttributeValues={":pk": {"S": user_pk(SUB)}})["Items"]
    assert rows == []
    for bucket, prefix in (("froop-dev-uploads", f"uploads/{SUB}/"), ("froop-dev-resumes", f"resume/{SUB}/")):
        listing = aws["s3"].list_object_versions(Bucket=bucket, Prefix=prefix)
        assert not listing.get("Versions") and not listing.get("DeleteMarkers")


def test_ops_t14_criterion_6_a_late_item_without_a_ttl_fails_the_run(world):
    aws, dev, fake = world
    smoke = sd.Smoke(aws, fake, dev, out=lambda line: None)
    smoke.sub, smoke.username = SUB, SUB
    original = smoke._delete_items

    def leave_one():
        original()
        fake.put({"PK": user_pk(SUB), "SK": "WORK#late", "itemType": "Work"})
        fake.put({"PK": user_pk(SUB), "SK": "COSTRES#a", "itemType": "CostReservation", "expiresAt": NOW})
    smoke._delete_items = leave_one
    with pytest.raises(sd.StepFailed, match="1 items without a TTL and 0 objects remain"):
        smoke.cleanup()


def test_ops_t14_a_dead_letter_message_fails_the_dlq_step(world):
    aws, dev, fake = world
    aws["sqs"].send_message(QueueUrl=dev.queues["render-dlq"], MessageBody="{}")
    ok, lines, _ = run(aws, dev, fake)
    assert not ok and "FAIL dead-letter queues empty (SYS-TC-11): dead-letter messages: render-dlq 1" in lines


def test_ops_t14_sign_in_rejects_a_refused_login():
    def http(method, url, headers=None, body=None):
        if "/oauth2/authorize" in url:
            return sd.Response(302, {"location": "/login?x=1"}, b"")
        if method == "GET":
            return sd.Response(200, {}, b'<input name="_csrf" value="c">')
        return sd.Response(200, {}, b"wrong password page")
    with pytest.raises(sd.StepFailed, match=r"sign-in was refused \(200\)"):
        sd.sign_in(http, "https://auth.example", "client", "https://dash.example/", EMAIL, "pw")


def test_ops_t16_criterion_4_the_smoke_run_reports_posting_sizes_in_counts_only(world):
    aws, dev, fake = world
    ok, lines, _ = run(aws, dev, fake)
    assert ok
    line, = [x for x in lines if "SYS-TC-12" in x]
    assert line == ("PASS postings fit the Matcher limits (SYS-TC-12, OPS-T16): 0 of 362 postings over the "
                    "input bound 48000; 0 size rejections recorded")


def test_ops_t16_criterion_4_too_many_oversize_postings_fail_the_run_and_still_clean_up(world):
    aws, dev, fake = world
    ok, lines, _ = run(aws, dev, fake, size_check=lambda smoke: size_report(over=40), size_threshold=0.05)
    assert not ok
    assert any(x.startswith("FAIL postings fit the Matcher limits") and "40 of 362" in x for x in lines)
    assert lines[-1].startswith("PASS cleanup")


def test_ops_t19_criterion_2_without_smoke_browser_the_browser_step_is_skipped(world):
    aws, dev, fake = world
    ok, lines, _ = run(aws, dev, fake, browser=None)
    assert ok and any(line.startswith("SKIP dashboard in a browser") for line in lines)


def test_ops_t19_criterion_1_the_browser_gets_the_throwaway_student_and_its_match(world):
    aws, dev, fake = world
    seen = []
    ok, lines, smoke = run(aws, dev, fake, browser=lambda *args: seen.append(args) or "fine")
    assert ok and len(seen) == 1
    url, user, password, posting_key = seen[0]
    assert (url, user, posting_key) == (dev.redirect_uri, dev.email, "jobicy.42") and password
    assert not any(password in line for line in lines)


def test_ops_t19_criterion_2_a_browser_problem_fails_the_run_and_still_cleans_up(world):
    import dashboard_smoke
    aws, dev, fake = world

    def broken(*args):
        raise dashboard_smoke.BrowserSmokeFailed("the Sources screen: console error")
    ok, lines, _ = run(aws, dev, fake, browser=broken)
    assert not ok
    assert "FAIL dashboard in a browser (SYS-TC-20, OPS-T19): the Sources screen: console error" in lines
    assert lines[-1].startswith("PASS cleanup")


def test_ops_t14_criterion_4_a_lagging_dead_letter_count_settles_and_passes(world):
    # Live lesson (2026-12-09): right after a redrive, SQS still counted the moved message.
    aws, dev, fake = world
    clock = Clock()
    smoke = sd.Smoke(aws, fake, dev, out=lambda line: None, sleep=clock.sleep, clock=clock)
    reads = iter([1, 0, 0, 0] + [0] * 20)
    smoke._depth = lambda url: next(reads)
    assert smoke.dlqs().endswith("dead-letter queues empty")
    assert clock.now > NOW  # it waited once instead of failing on the first read
