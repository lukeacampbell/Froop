"""OPS-T14: the scripted live smoke run for dev (SYS-TC-02 to SYS-TC-11, tracker AWS-38 to AWS-43).

    SMOKE_EMAIL=<verified sandbox address> python scripts/smoke_dev.py

One command walks a throwaway student through the whole product on dev and prints one PASS or
FAIL line per step. It never prints resume text, email addresses, tokens, passwords or account IDs.

- **Preflight (criterion 5):** reads the platform hourly and daily Bedrock caps from the Matcher's
  configuration and the current `CostCounter` items, and stops if either headroom is below
  `SMOKE_MIN_HEADROOM_MICRO_USD` (default 100000). It never changes any schedule variable.
- **Sign-in (criterion 2):** a throwaway Cognito user with a random password that exists only in
  memory, signed in through the hosted-UI code flow with PKCE (the AWS-37 method). The email is
  `SMOKE_EMAIL`, else the Notifier's verified SES sender (criterion 3); it must not already belong
  to a user.
- **Steps:** upload the synthetic `clean.tex` sample (EB-T08) and wait for `parsed`; set a title
  filter that selects the newest advertised posting; subscribe to Jobicy; two `matcher_recovery`
  invokes (SYS-TC-04); wait for the match to render; fetch the signed PDF (one page) and check that
  the unsigned URL is refused; regenerate that match once (SYS-TC-09, JDM-T09) and check the next
  generation, the release of the active request, the earlier PDF kept, and no email; delete the
  bank; check that every dead-letter queue is empty.
- **Delivery and redrive (criterion 4):** invokes the Notifier for the match's daily window twice and
  expects one send then none, unless another student's matches share that window (then the step is
  SKIP: invoking it would email them early). Then one real redrive: a duplicate JDM-I02 reference for
  the student's finished work goes into the empty match DLQ and a message-move task returns it to the
  match queue; the Matcher acknowledges it and the match is unchanged (no duplicate effect).
- **Cleanup (criterion 6), always, even after a failure:** waits for the match and render queues to
  drain, deletes every item under the student's `sub`, every object under its upload and resume
  prefixes (all versions), and the Cognito user, then fails if any item without a TTL remains.

A step prints PASS, FAIL or SKIP; SKIP is only for a step that would touch another student.
"""
import base64
import hashlib
import html
import json
import os
import re
import secrets
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from http.cookiejar import CookieJar
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "libs"))

from froop_keys import (  # noqa: E402
    JOBICY_SOURCE_ID, match, platform_cost_day, platform_cost_hour, recent_postings_gsi1pk, user_pk, utc_date, utc_hour,
)

REGION = "us-east-1"
SAMPLE = ROOT / "libs/experience_bank/samples/clean.tex"
DEFAULT_MIN_HEADROOM = 100_000
REDRIVE_ATTEMPTS = 3  # move tasks tried when SQS has not yet counted the dead letter
DEFAULT_SIZE_THRESHOLD = 0.05  # SYS-TC-12: share of stored postings allowed over the input bound
_PLAIN_TITLE = re.compile(r"^[a-z0-9 ]{3,60}$")


class StepFailed(Exception):
    """A step's check did not hold. The message is safe to print."""


class StepSkipped(Exception):
    """A step that would harm someone else's data was not run. The run still passes."""


# --- HTTP (standard library only, so CI needs nothing new) ---------------------------

class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


@dataclass
class Response:
    status: int
    headers: dict
    body: bytes

    def json(self):
        return json.loads(self.body or b"null")


def make_http():
    """A cookie-keeping client that doesn't follow redirects (the code flow reads `Location`)."""
    opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(CookieJar()), _NoRedirect())

    def http(method, url, headers=None, body=None):
        request = urllib.request.Request(url, data=body, method=method, headers=headers or {})
        try:
            with opener.open(request, timeout=30) as reply:
                return Response(reply.status, {k.lower(): v for k, v in reply.headers.items()}, reply.read())
        except urllib.error.HTTPError as err:
            return Response(err.code, {k.lower(): v for k, v in err.headers.items()}, err.read())
    return http


def multipart(fields, file_field, filename, content):
    """Encode a presigned S3 POST: the policy fields first, the file last."""
    boundary = uuid.uuid4().hex
    parts = []
    for name, value in fields.items():
        parts.append(f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"\r\n\r\n{value}\r\n'.encode())
    parts.append((f'--{boundary}\r\nContent-Disposition: form-data; name="{file_field}"; filename="{filename}"\r\n'
                  "Content-Type: application/x-tex\r\n\r\n").encode() + content + b"\r\n")
    parts.append(f"--{boundary}--\r\n".encode())
    return b"".join(parts), f"multipart/form-data; boundary={boundary}"


def pdf_pages(data):
    """Count the page objects in a PDF (enough for the Renderer's uncompressed page tree)."""
    if not data.startswith(b"%PDF"):
        raise StepFailed("the signed link did not return a PDF")
    counts = [int(n) for n in re.findall(rb"/Type\s*/Pages\b[^>]*?/Count\s+(\d+)", data)]
    return max(counts) if counts else len(re.findall(rb"/Type\s*/Page\b(?!s)", data))


# --- Hosted-UI code flow with PKCE (AWS-37) ------------------------------------------

def sign_in(http, domain_url, client_id, redirect_uri, username, password):
    """Return an access token with the `openid` scope (WEB-002); ID and SRP tokens get 403."""
    verifier = secrets.token_urlsafe(48)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    query = urllib.parse.urlencode({
        "response_type": "code", "client_id": client_id, "redirect_uri": redirect_uri, "scope": "openid email",
        "code_challenge": challenge, "code_challenge_method": "S256", "state": secrets.token_urlsafe(16)})
    reply = http("GET", f"{domain_url}/oauth2/authorize?{query}")
    login_url = urllib.parse.urljoin(domain_url, reply.headers.get("location", "")) if reply.status in (301, 302, 303) \
        else f"{domain_url}/login?{query}"
    page = http("GET", login_url)
    csrf = re.search(rb'name="_csrf"\s+value="([^"]+)"', page.body) or re.search(
        rb'value="([^"]+)"\s+name="_csrf"', page.body)
    if page.status != 200 or not csrf:
        raise StepFailed(f"the hosted sign-in page did not load ({page.status})")
    form = urllib.parse.urlencode({"_csrf": html.unescape(csrf.group(1).decode()), "username": username,
                                   "password": password, "signInSubmitButton": "Sign in"}).encode()
    posted = http("POST", login_url, {"Content-Type": "application/x-www-form-urlencoded"}, form)
    location = posted.headers.get("location", "")
    code = urllib.parse.parse_qs(urllib.parse.urlparse(location).query).get("code")
    if posted.status not in (302, 303) or not code:
        raise StepFailed(f"sign-in was refused ({posted.status})")
    token = http("POST", f"{domain_url}/oauth2/token", {"Content-Type": "application/x-www-form-urlencoded"},
                 urllib.parse.urlencode({"grant_type": "authorization_code", "client_id": client_id,
                                         "code": code[0], "redirect_uri": redirect_uri,
                                         "code_verifier": verifier}).encode())
    if token.status != 200 or "access_token" not in token.json():
        raise StepFailed(f"the token exchange failed ({token.status})")
    return token.json()["access_token"]


# --- Configuration, read from dev at run time -----------------------------------------

@dataclass
class Dev:
    table: str
    uploads_bucket: str
    resumes_bucket: str
    pool_id: str
    client_id: str
    domain_url: str
    redirect_uri: str
    api_url: str
    email: str
    cap_hour: int
    cap_day: int
    queues: dict = field(default_factory=dict)  # name -> URL

    def __repr__(self):  # never print the address
        return "Dev(<configured>)"


def discover(aws, env="dev", email=None):
    """Read everything the run needs from dev (read-only). Nothing secret is printed."""
    idp, lam, sqs = aws["cognito-idp"], aws["lambda"], aws["sqs"]
    pools = [p for p in idp.list_user_pools(MaxResults=60)["UserPools"] if p["Name"] == f"froop-{env}-students"]
    if len(pools) != 1:
        raise StepFailed("the dev user pool was not found")
    pool_id = pools[0]["Id"]
    pool = idp.describe_user_pool(UserPoolId=pool_id)["UserPool"]
    clients = [c for c in idp.list_user_pool_clients(UserPoolId=pool_id, MaxResults=60)["UserPoolClients"]
               if c["ClientName"] == f"froop-{env}-dashboard"]
    if len(clients) != 1 or not pool.get("Domain"):
        raise StepFailed("the dashboard app client or hosted-UI domain was not found")
    client = idp.describe_user_pool_client(UserPoolId=pool_id, ClientId=clients[0]["ClientId"])["UserPoolClient"]
    redirect = next((u for u in client.get("CallbackURLs", []) if u.startswith("https://")), None)
    api = [a for a in aws["apigatewayv2"].get_apis()["Items"] if a["Name"] == f"froop-{env}-api"]
    if not redirect or len(api) != 1:
        raise StepFailed("the dashboard callback URL or the API was not found")
    api_env = lam.get_function_configuration(FunctionName=f"froop-{env}-api")["Environment"]["Variables"]
    matcher_env = lam.get_function_configuration(FunctionName=f"froop-{env}-matcher")["Environment"]["Variables"]
    if not email:
        notifier = lam.get_function_configuration(FunctionName=f"froop-{env}-notifier")["Environment"]["Variables"]
        email = notifier.get("SES_SENDER_ADDRESS")
    if not email:
        raise StepFailed("set SMOKE_EMAIL to a verified SES sandbox address")
    if idp.list_users(UserPoolId=pool_id, Filter=f'email = "{email}"', Limit=1)["Users"]:
        raise StepFailed("the smoke address already belongs to a user; set SMOKE_EMAIL to another verified address")
    queues = {}
    for name in ("match", "match-dlq", "render", "render-dlq", "parser-dlq", "discovery-dlq"):
        try:
            queues[name] = sqs.get_queue_url(QueueName=f"froop-{env}-{name}")["QueueUrl"]
        except sqs.exceptions.QueueDoesNotExist:
            continue
    return Dev(table=api_env["TABLE_NAME"], uploads_bucket=api_env["UPLOADS_BUCKET"],
               resumes_bucket=api_env["RESUMES_BUCKET"], pool_id=pool_id, client_id=client["ClientId"],
               domain_url=f"https://{pool['Domain']}.auth.{REGION}.amazoncognito.com", redirect_uri=redirect,
               api_url=api[0]["ApiEndpoint"].rstrip("/"), email=email,
               cap_hour=int(matcher_env["COST_CAP_PLATFORM_PER_HOUR"]),
               cap_day=int(matcher_env["COST_CAP_PLATFORM_PER_DAY"]), queues=queues)


# --- The run --------------------------------------------------------------------------

class Smoke:
    def __init__(self, aws, http, dev, *, out=print, sleep=time.sleep, clock=time.time,
                 min_headroom=DEFAULT_MIN_HEADROOM, timeouts=None, size_check=None,
                 size_threshold=DEFAULT_SIZE_THRESHOLD, browser=None):
        self.aws, self.http, self.dev, self.out = aws, http, dev, out
        self.sleep, self.clock, self.min_headroom = sleep, clock, min_headroom
        self.size_check, self.size_threshold = size_check or live_size_report, size_threshold
        self.browser = browser  # OPS-T19: None skips the browser step; smoke.yml turns it on
        self._password = None  # the throwaway student's, kept only for the browser step; never printed
        self.timeouts = {"parse": 120, "match": 600, "regenerate": 600, "drain": 300, "poll": 5, "recovery_gap": 30, "dlq_settle": 120}
        self.timeouts.update(timeouts or {})
        self.results, self.token, self.sub, self.username = [], None, None, None
        self.posting_key, self.first_generation, self.notify_before = None, None, None

    # helpers
    def api(self, method, path, body=None, headers=None, expect=(200,)):
        hdrs = {"Authorization": f"Bearer {self.token}", **(headers or {})}
        data = None
        if body is not None:
            data, hdrs["Content-Type"] = json.dumps(body).encode(), "application/json"
        reply = self.http(method, f"{self.dev.api_url}{path}", hdrs, data)
        if reply.status not in expect:
            raise StepFailed(f"{method} {path.split('?')[0]} returned {reply.status}")
        return reply

    def wait(self, what, check, limit):
        deadline = self.clock() + self.timeouts[limit]
        while True:
            value = check()
            if value:
                return value
            if self.clock() >= deadline:
                raise StepFailed(f"timed out waiting for {what}")
            self.sleep(self.timeouts["poll"])

    def step(self, name, fn):
        try:
            detail = fn() or ""
            self.results.append((name, True, detail))
            self.out(f"PASS {name}{(': ' + detail) if detail else ''}")
            return True
        except StepSkipped as err:
            self.results.append((name, True, f"skipped: {err}"))
            self.out(f"SKIP {name}: {err}")
            return True
        except Exception as err:  # every failure is reported, then the run stops and cleans up
            reason = str(err) if isinstance(err, StepFailed) else type(err).__name__
            self.results.append((name, False, reason))
            self.out(f"FAIL {name}: {reason}")
            return False

    # steps
    def preflight(self):
        table = self.aws["dynamodb"]
        now = datetime.fromtimestamp(self.clock(), timezone.utc)
        rows = []
        for key, cap in ((platform_cost_hour(utc_hour(now)), self.dev.cap_hour),
                         (platform_cost_day(utc_date(now)), self.dev.cap_day)):
            item = table.get_item(TableName=self.dev.table, Key={k: {"S": v} for k, v in key.items()}).get("Item")
            reserved = int(item["reservedMicroUsd"]["N"]) if item and "reservedMicroUsd" in item else 0
            rows.append(cap - reserved)
        if min(rows) < self.min_headroom:
            raise StepFailed(f"Bedrock cap headroom {min(rows)} micro-USD is below {self.min_headroom}; not starting")
        return f"headroom hour {rows[0]}, day {rows[1]} micro-USD"

    def create_user(self):
        idp = self.aws["cognito-idp"]
        password = "Aa1!" + secrets.token_urlsafe(24)
        user = idp.admin_create_user(UserPoolId=self.dev.pool_id, Username=self.dev.email, MessageAction="SUPPRESS",
                                     TemporaryPassword=password,
                                     UserAttributes=[{"Name": "email", "Value": self.dev.email},
                                                     {"Name": "email_verified", "Value": "true"}])["User"]
        self.username = user["Username"]
        self.sub = next(a["Value"] for a in user["Attributes"] if a["Name"] == "sub")
        idp.admin_set_user_password(UserPoolId=self.dev.pool_id, Username=self.username, Password=password,
                                    Permanent=True)
        self._password = password
        self.token = sign_in(self.http, self.dev.domain_url, self.dev.client_id, self.dev.redirect_uri,
                             self.dev.email, password)
        self.api("GET", "/me")
        return "throwaway user signed in through the hosted UI; GET /me 200"

    def upload(self):
        reply = self.api("POST", "/uploads", body={}).json()
        body, ctype = multipart(reply["upload"]["fields"], "file", "resume.tex", SAMPLE.read_bytes())
        posted = self.http("POST", reply["upload"]["url"], {"Content-Type": ctype}, body)
        if posted.status not in (200, 201, 204):
            raise StepFailed(f"the presigned upload returned {posted.status}")

        def parsed():
            status = self.api("GET", "/experience").json()
            if status["status"] in ("failed", "expired", "superseded"):
                raise StepFailed(f"the upload ended {status['status']}")
            return status if status["status"] in ("parsed", "parsed_with_unclassified") else None
        return self.wait("the parser", parsed, "parse")["status"]

    def choose_posting(self):
        """The newest advertised posting with a plain title; its title becomes the only filter."""
        now = int(self.clock())
        query = {"TableName": self.dev.table, "IndexName": "GSI1", "ScanIndexForward": False, "Limit": 50,
                 "KeyConditionExpression": "GSI1PK = :pk",
                 "ExpressionAttributeValues": {":pk": {"S": recent_postings_gsi1pk(JOBICY_SOURCE_ID)}}}
        for _ in range(10):
            page = self.aws["dynamodb"].query(**query)
            for row in page.get("Items", []):
                title = " ".join(row.get("title", {}).get("S", "").casefold().split())
                if (row.get("availability", {}).get("S") == "advertised" and _PLAIN_TITLE.match(title)
                        and int(row.get("expiresAt", {}).get("N", "0")) > now + 3600):
                    self.posting_key = row["PK"]["S"].split("#", 1)[1]
                    return title
            if "LastEvaluatedKey" not in page:
                break
            query["ExclusiveStartKey"] = page["LastEvaluatedKey"]
        raise StepFailed("no advertised posting with a plain title to target")

    def settings_and_subscribe(self):
        title = self.choose_posting()
        self.api("PUT", "/me", body={"deliveryMode": "daily", "titleIncludes": [title], "titleExcludes": [],
                                     "locationIncludes": []})
        self.api("POST", f"/subscriptions/{JOBICY_SOURCE_ID}", expect=(201,))
        return "daily delivery, one-title filter, subscribed to Jobicy"

    def _recover(self, which):
        payload = json.dumps({"schemaVersion": 1, "task": "matcher_recovery"}).encode()
        reply = self.aws["lambda"].invoke(FunctionName="froop-dev-matcher", Payload=payload)
        result = json.loads(reply["Payload"].read() or b"{}")
        if reply.get("FunctionError") or result.get("status") != "complete":
            raise StepFailed(f"recovery invoke {which} did not complete")
        return str(result.get("pages"))

    def recovery(self):
        first = self._recover(1)
        self.sleep(self.timeouts["recovery_gap"])
        return f"two invokes complete ({first}, {self._recover(2)} pages)"

    def match_rendered(self):
        def rendered():
            items = self.api("GET", "/matches").json()["items"]
            hit = next((m for m in items if m["postingKey"] == self.posting_key), None)
            return hit if hit and hit.get("renderStatus") == "rendered" else None
        self.wait("the match to render", rendered, "match")
        detail = self.api("GET", f"/matches/{self.posting_key}").json()
        self.first_generation = detail["resume"]["generation"]
        self.notify_before = detail.get("notifyStatus")
        return f"match rendered at generation {self.first_generation}"

    def pdf(self):
        url = self.api("GET", f"/matches/{self.posting_key}").json()["resume"]["url"]
        signed = self.http("GET", url)
        if signed.status != 200:
            raise StepFailed(f"the signed link returned {signed.status}")
        pages = pdf_pages(signed.body)
        if pages != 1:
            raise StepFailed(f"the PDF has {pages} pages")
        unsigned = self.http("GET", url.split("?", 1)[0])
        if unsigned.status not in (401, 403):
            raise StepFailed(f"the unsigned URL returned {unsigned.status}")
        return f"one page; unsigned URL refused ({unsigned.status})"

    def regenerate(self):
        key = str(uuid.uuid4())
        path = f"/matches/{self.posting_key}/regenerate"
        first = self.api("POST", path, headers={"Idempotency-Key": key}, expect=(202,)).json()["requestId"]
        again = self.api("POST", path, headers={"Idempotency-Key": key}, expect=(202,)).json()["requestId"]
        if first != again:
            raise StepFailed("a replayed Idempotency-Key returned a different request")
        # The API sends the reference only when MATCH_QUEUE_URL is set; otherwise the hourly recovery
        # sends the pending command (DB-AP16). One recovery invoke does that now, whichever applies.
        self._recover("for the regeneration")

        def done():
            m = self.api("GET", f"/matches/{self.posting_key}").json()
            fresh = (m.get("resume") and m["resume"]["generation"] == self.first_generation + 1
                     and m.get("renderStatus") == "rendered" and not m.get("regenerating"))
            return m if fresh else None
        m = self.wait("the regenerated resume", done, "regenerate")
        if self.first_generation not in [r["generation"] for r in m["earlierResumes"]]:
            raise StepFailed("the earlier PDF was not kept")
        if m.get("notifyStatus") != self.notify_before:
            raise StepFailed("the regeneration changed the email state")
        return (f"generation {self.first_generation} -> {m['resume']['generation']}, request released, "
                "earlier PDF kept, no email")

    def dashboard(self):
        """OPS-T19 (SYS-TC-20): every screen in a headless browser, then the match's PDF link."""
        if self.browser is None:
            raise StepSkipped("SMOKE_BROWSER is not set; the smoke workflow runs it")
        import dashboard_smoke
        try:
            return self.browser(self.dev.redirect_uri, self.dev.email, self._password, self.posting_key)
        except dashboard_smoke.BrowserSmokeFailed as err:
            raise StepFailed(str(err)) from None

    def _match_item(self):
        key = {k: {"S": v} for k, v in match(self.sub, self.posting_key).items() if k in ("PK", "SK")}
        return self.aws["dynamodb"].get_item(TableName=self.dev.table, Key=key, ConsistentRead=True).get("Item", {})

    def daily_send(self):
        """One send in the delivery state (AWS-42): the Notifier for the match's daily window, twice.
        Skipped when another student has matches in that window: invoking it would email them early."""
        bucket = self._match_item().get("GSI2PK", {}).get("S", "")
        if not bucket.startswith("DIGEST#daily#"):
            raise StepFailed("the match has no daily digest mark")
        others = self.aws["dynamodb"].query(
            TableName=self.dev.table, IndexName="GSI2", KeyConditionExpression="GSI2PK = :b",
            FilterExpression="PK <> :me", ExpressionAttributeValues={":b": {"S": bucket}, ":me": {"S": user_pk(self.sub)}},
            Select="COUNT")["Count"]
        if others:
            raise StepSkipped(f"{others} other matches share this daily window; not invoking the digest")
        event = json.dumps({"schemaVersion": 1, "mode": "daily",
                            "scheduledTime": bucket.rsplit("#", 1)[1] + "T13:00:00Z"}).encode()
        sent = []
        for _ in range(2):
            reply = self.aws["lambda"].invoke(FunctionName="froop-dev-notifier", Payload=event)
            if reply.get("FunctionError"):
                raise StepFailed("the Notifier failed")
            sent.append(int(json.loads(reply["Payload"].read() or b"{}").get("sent", 0)))
        status = self._match_item().get("notifyStatus", {}).get("S")
        if sent != [1, 0] or status != "sent":
            raise StepFailed(f"digest sends {sent}, match notifyStatus {status}")
        return "one digest sent, a repeat sent nothing, match is sent"

    def redrive(self):
        """One DLQ redrive with no duplicate effect (AWS-43): a duplicate JDM-I02 reference for this
        student's finished work goes to the empty match DLQ and is moved back to the match queue."""
        sqs, dlq, source = self.aws["sqs"], self.dev.queues["match-dlq"], self.dev.queues["match"]
        if self._depth(dlq):
            raise StepSkipped("match-dlq already holds messages; not moving anyone else's")
        works = [i for i in self._items() if i.get("workType", {}).get("S") == "new_match"
                 and i.get("postingKey", {}).get("S") == self.posting_key]
        if len(works) != 1:
            raise StepFailed("the match's new-match work was not found")
        before = self._match_item()
        work_id = works[0]["workId"]["S"]
        sqs.send_message(QueueUrl=dlq, MessageBody=json.dumps({"schemaVersion": 1, "sub": self.sub, "workId": work_id}))
        arn = lambda url: sqs.get_queue_attributes(QueueUrl=url, AttributeNames=["QueueArn"])["Attributes"]["QueueArn"]  # noqa: E731
        try:
            # SQS counts lag: a move task started before the message is counted moves nothing
            # (seen live 2026-12-08 and 2026-12-09), so an empty move is retried a few times.
            self.wait("the dead letter to be counted", lambda: self._depth(dlq) >= 1, "drain")
            for attempt in range(1, REDRIVE_ATTEMPTS + 1):
                earlier = self._move_tasks(arn(dlq))
                handle = sqs.start_message_move_task(SourceArn=arn(dlq), DestinationArn=arn(source))["TaskHandle"]
                finished = lambda: self._move_finished(arn(dlq), handle, earlier, dlq, source)  # noqa: E731
                if self.wait("the redrive", finished, "drain") == "moved":
                    break
                if attempt == REDRIVE_ATTEMPTS:
                    raise StepFailed("the move task moved no message")
                self.sleep(self.timeouts["poll"])
        except Exception:
            self._remove_dead_letter(dlq, work_id)  # a failed step never leaves its message to page someone
            raise
        after = self._match_item()
        if (after.get("generation"), after.get("renderStatus")) != (before.get("generation"), before.get("renderStatus")):
            raise StepFailed("the redriven reference changed the match")
        return "duplicate reference moved back and consumed; match unchanged"

    def _move_tasks(self, dlq_arn):
        return self.aws["sqs"].list_message_move_tasks(SourceArn=dlq_arn, MaxResults=10).get("Results", [])

    def _move_finished(self, dlq_arn, handle, earlier, dlq, source):
        """'moved' once the task moved the message and both queues are empty; 'empty' if it moved
        nothing; None while it runs. Only a running task carries its TaskHandle, so a finished one
        is ours if it is not among the tasks listed before it started."""
        seen = {t.get("StartedTimestamp") for t in earlier}
        task = next((t for t in self._move_tasks(dlq_arn) if t.get("TaskHandle") == handle
                     or ("TaskHandle" not in t and t.get("StartedTimestamp") not in seen)), {})
        if task.get("Status") in ("FAILED", "CANCELLED"):
            raise StepFailed(f"the move task ended {task['Status']}")
        if task.get("Status") != "COMPLETED":
            return None
        if int(task.get("ApproximateNumberOfMessagesMoved", 0)) < 1:
            return "empty"
        return "moved" if not self._depth(dlq) and not self._depth(source) else None

    def _remove_dead_letter(self, dlq, work_id):
        """Delete only this run's duplicate reference from the match DLQ."""
        sqs = self.aws["sqs"]
        for msg in sqs.receive_message(QueueUrl=dlq, MaxNumberOfMessages=10, WaitTimeSeconds=1).get("Messages", []):
            try:
                body = json.loads(msg["Body"])
            except ValueError:
                continue
            if body.get("sub") == self.sub and body.get("workId") == work_id:
                sqs.delete_message(QueueUrl=dlq, ReceiptHandle=msg["ReceiptHandle"])

    def _depth(self, url):
        attrs = self.aws["sqs"].get_queue_attributes(QueueUrl=url, AttributeNames=[
            "ApproximateNumberOfMessages", "ApproximateNumberOfMessagesNotVisible"])["Attributes"]
        return sum(int(v) for v in attrs.values())

    def delete_bank(self):
        self.api("DELETE", "/experience", expect=(204,))
        status = self.api("GET", "/experience").json()
        if status.get("bank"):
            raise StepFailed("the bank is still there")
        return f"bank deleted; upload status {status['status']}"

    def dlqs(self):
        """Every dead-letter queue is empty. SQS's approximate counts lag a just-finished redrive, so
        a count above zero is read again until it settles (seen live 2026-12-09, run 48209245502)."""
        def depths():
            return {name: self._depth(url) for name, url in self.dev.queues.items() if name.endswith("dlq")}
        last = {}

        def settled():
            last.clear()
            last.update(depths())
            return not any(last.values())
        try:
            self.wait("the dead-letter counts to settle", settled, "dlq_settle")
        except StepFailed:
            busy = {k: v for k, v in last.items() if v}
            raise StepFailed("dead-letter messages: " + ", ".join(f"{k} {v}" for k, v in sorted(busy.items()))) from None
        return f"{len(last)} dead-letter queues empty"

    def sizes(self):
        """OPS-T16 criterion 4 (SYS-TC-12): stored postings against the deployed Matcher input bound.
        Read-only; reports counts only."""
        import limits_live
        report = self.size_check(self)
        problems = limits_live.check(report, self.size_threshold)
        if problems:
            raise StepFailed(problems[0])
        return (f"{report['overLimit']} of {report['postings']} postings over the input bound "
                f"{report['limits']['input']}; {report['recordedSizeRejections']} size rejections recorded")

    # cleanup (criterion 6)
    def drain(self):
        def idle():
            for name in ("match", "render"):
                if name in self.dev.queues:
                    attrs = self.aws["sqs"].get_queue_attributes(QueueUrl=self.dev.queues[name], AttributeNames=[
                        "ApproximateNumberOfMessages", "ApproximateNumberOfMessagesNotVisible"])["Attributes"]
                    if any(int(v) for v in attrs.values()):
                        return False
            return True
        try:
            self.wait("the match and render queues to drain", idle, "drain")
        except StepFailed:
            pass  # clean up anyway; the leftover check below reports what remains

    def cleanup(self):
        if self.sub:
            self.drain()
            self._delete_items()
            for bucket, prefix in ((self.dev.uploads_bucket, f"uploads/{self.sub}/"),
                                   (self.dev.resumes_bucket, f"resume/{self.sub}/")):
                self._delete_objects(bucket, prefix)
        if self.username:
            self.aws["cognito-idp"].admin_delete_user(UserPoolId=self.dev.pool_id, Username=self.username)
        if not self.sub:
            return "nothing was created"
        left = [i for i in self._items() if "expiresAt" not in i]
        objects = sum(self._count_objects(b, p) for b, p in ((self.dev.uploads_bucket, f"uploads/{self.sub}/"),
                                                             (self.dev.resumes_bucket, f"resume/{self.sub}/")))
        if left or objects:
            raise StepFailed(f"{len(left)} items without a TTL and {objects} objects remain")
        return "user, items and objects deleted"

    def _items(self):
        rows, query = [], {"TableName": self.dev.table, "KeyConditionExpression": "PK = :pk",
                           "ExpressionAttributeValues": {":pk": {"S": user_pk(self.sub)}}}
        while True:
            page = self.aws["dynamodb"].query(**query)
            rows += page.get("Items", [])
            if "LastEvaluatedKey" not in page:
                return rows
            query["ExclusiveStartKey"] = page["LastEvaluatedKey"]

    def _delete_items(self):
        for row in self._items():
            self.aws["dynamodb"].delete_item(TableName=self.dev.table, Key={"PK": row["PK"], "SK": row["SK"]})

    def _versions(self, bucket, prefix):
        found = []
        for page in self.aws["s3"].get_paginator("list_object_versions").paginate(Bucket=bucket, Prefix=prefix):
            found += [(v["Key"], v["VersionId"]) for v in page.get("Versions", []) + page.get("DeleteMarkers", [])]
        return found

    def _delete_objects(self, bucket, prefix):
        for key, version in self._versions(bucket, prefix):
            self.aws["s3"].delete_object(Bucket=bucket, Key=key, VersionId=version)

    def _count_objects(self, bucket, prefix):
        return len(self._versions(bucket, prefix))

    def run(self):
        try:
            for name, fn in (("preflight: Bedrock cap headroom", self.preflight),
                             ("sign in (AWS-37)", self.create_user),
                             ("upload and parse (SYS-TC-02, AWS-38)", self.upload),
                             ("settings and subscribe (SYS-TC-03, AWS-39)", self.settings_and_subscribe),
                             ("two matcher_recovery invokes (SYS-TC-04)", self.recovery),
                             ("match created and rendered (SYS-TC-05, AWS-40)", self.match_rendered),
                             ("signed one-page PDF (SYS-TC-06, AWS-41)", self.pdf),
                             ("regeneration (SYS-TC-09, JDM-T09)", self.regenerate),
                             ("dashboard in a browser (SYS-TC-20, OPS-T19)", self.dashboard),
                             ("daily digest sends once (SYS-TC-07, AWS-42)", self.daily_send),
                             ("DLQ redrive without a duplicate (SYS-TC-11, AWS-43)", self.redrive),
                             ("delete the bank (SYS-TC-10, AWS-43)", self.delete_bank),
                             ("dead-letter queues empty (SYS-TC-11)", self.dlqs),
                             ("postings fit the Matcher limits (SYS-TC-12, OPS-T16)", self.sizes)):
                if not self.step(name, fn):
                    break
        finally:
            self.step("cleanup: nothing left under the student (criterion 6)", self.cleanup)
        return all(ok for _, ok, _ in self.results)


def live_size_report(smoke):
    """limits_live's report for the deployed Matcher, with the realistic two-page bank (OPS-T16)."""
    import limits_live
    bank = json.loads(limits_live.DEFAULT_BANK.read_text(encoding="utf-8"))
    return limits_live.size_report(smoke.aws["lambda"], smoke.aws["dynamodb"], smoke.dev.table, bank)


def live_browser():
    import dashboard_smoke
    return dashboard_smoke.run_in_chromium


def clients():
    import boto3
    return {name: boto3.client(name, region_name=REGION)
            for name in ("cognito-idp", "lambda", "sqs", "dynamodb", "s3", "apigatewayv2")}


def main():
    aws = clients()
    try:
        dev = discover(aws, email=os.environ.get("SMOKE_EMAIL"))
    except StepFailed as err:
        print(f"FAIL configuration: {err}")
        return 1
    smoke = Smoke(aws, make_http(), dev,
                  min_headroom=int(os.environ.get("SMOKE_MIN_HEADROOM_MICRO_USD", DEFAULT_MIN_HEADROOM)),
                  size_threshold=float(os.environ.get("SMOKE_SIZE_REJECTION_THRESHOLD", DEFAULT_SIZE_THRESHOLD)),
                  browser=live_browser() if os.environ.get("SMOKE_BROWSER") else None)
    ok = smoke.run()
    print("smoke run " + ("passed" if ok else "failed"))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
