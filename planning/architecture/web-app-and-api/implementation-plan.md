# Web App and API Implementation Plan

Owner: Graham Cohick.
Date: 2026-11-18, revised 2026-11-23. Phase: Architecture Planning. State: Draft.

This plan builds the design in `architecture.md`: decisions WEB-001 to WEB-014 (Accepted) and interfaces WEB-I01 (Accepted) and WEB-I02 (Accepted). No application or test code exists yet. Phase 2 begins only after a human confirms it under `planning/AGENTS.md`.

**What the statuses mean here.** `Planned` means everything the task depends on is Accepted. `Blocked` means a named decision, interface, or question still needs agreement before the task can be built. It doesn't mean the task was tried and failed.

**Order.** The API's foundations (T01) → infrastructure (T02 to T04) → API endpoints (T05 to T10) → the dashboard (T11 to T16). The dashboard shell (T11) depends only on this area's own decisions, so it can start alongside T01.

**Local development.** The dashboard runs locally (`localhost:5173`) against the dev API and dev Cognito, which allow that origin and callback (WEB-T02 criterion 4, WEB-T03 criterion 4). The API's unit tests run against a local DynamoDB stand-in, never against dev.

**Tests.** Each task includes unit tests for its acceptance criteria in Phase 2. Tests that cross areas, such as an upload that ends in a parsed bank, belong to the Phase 3 test plans.

**Tasks in other areas.** Tasks cite the other areas' task IDs, which Ryan Fusco supplied on 2026-11-19 (WEB-Q07).

**What's still in the way (updated 2026-12-07).** Nothing. DB-I04 amendment A, the last contract these tasks waited on, was Accepted on 2026-12-06 (Luke Campbell, PR #65), and WEB-T10, T12, and T14 are Done. What keeps WEB-T02 to T04, T11, and T16 from Done is a dev deploy that succeeds, not a contract.

## API foundations

### WEB-T01: Build the API's request handling
Depends on: WEB-001, WEB-005
Acceptance criteria:
1. `GET /health` returns 200 without a token and reads nothing from the table or S3.
2. Every other route in WEB-001, as amended by WEB-015, exists. A request that arrives without the authorizer's `sub` claim gets 401, and the handler for that route does not run.
3. A handler receives the user's `sub` only from the authorizer's claims. A `sub` supplied in the path, query, or body is never used as the user.
4. Every error response is `{"error": {"code", "message"}}` with status 400, 401, 404, 409, or 429. An unhandled exception returns 500 with no stack trace or internal detail in the body.
5. A JSON body with a field the endpoint doesn't define is rejected with 400.
6. Logs are JSON and include the route, the status, and `sub`. A test that sends a token, an email address, and resume text through each route finds none of them in the log output.
7. Test claims for local development can be supplied only when a development setting is on. With that setting off, as in every deployed environment, a request without authorizer claims gets 401.
Status: Done (2026-12-03). Built and merged to `main` in PR #7, with fixes in PR #30. Its unit tests pass in CI: `ci.yml` (OPS-T06, PR #11) ran them on `main` at commit 4cc75fd.
Implementation notes (2026-12-02), confirmed by Graham Cohick (2026-12-06):
- **Three routes are left out:** `POST /sources`, `DELETE /sources/{sourceId}`, and `POST /sources/{sourceId}/refresh`. Criterion 2 says every route in WEB-001, but WEB-015 and JDM-I01 amendment A remove these three for the fixed Jobicy feed. A test checks that they answer 404. Graham Cohick marked WEB-015 Accepted and in effect on 2026-12-02, and criterion 2 and WEB-001 now say so.
- **Routes whose handlers aren't built answer 501 `not_implemented`.** That status isn't in WEB-I01. It disappears as WEB-T05 to WEB-T10 build each handler.
- **Sign-in is checked before the body is read.** FastAPI parses a JSON body before its dependencies run, so a request with no claims and a malformed body would otherwise get 400. A custom route class checks first, and a test covers it.
- **The local test-claims setting** is the environment variable `FROOP_DEV_AUTH=1` with an `x-froop-dev-sub` header. It is ignored whenever `AWS_LAMBDA_FUNCTION_NAME` is set (criterion 7, WEB-005).
- **Not in this task:** the Dockerfile and image (WEB-T03, OPS-T05), and any AWS call.

## Infrastructure

### WEB-T02: Provision sign-in
Depends on: WEB-002, WEB-004, OPS-011, OPS-I01, OPS-T02, OPS-T03
Acceptance criteria:
1. The `app` Terraform module creates a Cognito user pool, a hosted UI domain, and one public app client with no secret, limited to the authorization code flow with the `openid` and `email` scopes.
2. Sign-up requires a verified email address.
3. Self sign-up is controlled by one variable for each environment, and it is off by default. With it off, the hosted UI offers no sign-up and a sign-up request is refused. With it on, a new student can sign up.
4. Callback and sign-out URLs come from a variable for each environment. Localhost is allowed in dev and not in prod.
5. The module outputs the user pool ID, the client ID, and the hosted UI domain, for the API's authorizer and the dashboard's build.
Status: Done (2026-12-07). Merged to `main` in PR #9 (2026-12-03), called from `infra/envs/dev` as `module "app"` (OPS-T03, PR #37), and applied to dev by Deploy run 47729581038 (2026-12-07). Its Terraform tests run in CI: `ci.yml`'s Terraform job ran `terraform test` on `infra/modules/app` in that run, 34 passed, 0 failed (`sign_in.tftest.hcl` has a run for each criterion, including self sign-up on). Checked against dev on 2026-12-07 with read-only calls (Ryan Fusco for Graham Cohick): criterion 1, one app client, no secret, OAuth flow `code` only, scopes `openid` and `email`, the hosted UI domain exists, and the implicit flow is refused (`unauthorized_client`); sign-in by the code flow with PKCE issued tokens and `GET /me` returned 200 (AWS-37). Criterion 2, email is the username and is auto-verified. Criterion 3, dev has self sign-up off (admin-only user creation), the hosted UI login page offers no sign-up link, and its `/signup` page redirects to the error page; the "on" case is covered by the Terraform test only, since turning it on in dev wasn't part of this check. Criterion 4, the callback and sign-out URLs are the CloudFront address and `http://localhost:5173/` (dev allows localhost); any other redirect URI gets `redirect_mismatch`; there is no prod (OPS-013, WEB-Q09). Criterion 5, the deploy's dashboard build took the pool's issuer, client ID and hosted UI domain from the module's outputs. Graham Cohick, the area owner, checked this status and its evidence and confirms it (2026-12-08).
Implementation notes (2026-12-02), confirmed by Graham Cohick (2026-12-06):
- *Update (2026-12-06): the first bullet below is out of date. `module "app"` has been called from `infra/envs/dev` since OPS-T03 (PR #37).*
- **Not wired into `infra/envs/dev`.** That folder is shared, OPS-T03 hasn't built the environment, and the one root there today is the Jobicy worker's (JDM-Q10). Adding the `module "app"` block is a change every owner reviews.
- **Tested against a mocked provider only.** The tests check the configuration Terraform would send. Whether Cognito accepts it, and criterion 3's "a sign-up request is refused", can only be confirmed once it is applied to the dev account.
- **Criterion 4's localhost rule** is a variable, `allow_localhost_urls`, off by default. With it off, a localhost URL fails validation. Plain `http://` is refused for any other host.
- **The app client allows two sign-in flows:** refresh tokens and SRP, which the hosted UI uses. The plain-password and admin flows are closed.
- **Extra output:** `issuer_url`, alongside the three in criterion 5, because the JWT authorizer (WEB-T03) and the dashboard's `VITE_COGNITO_AUTHORITY` (WEB-T11) both need it.
- **The pool has deletion protection on** by default, since deleting it deletes every student's account.
- **`hosted_ui_domain_prefix` must be unique in the region,** so each environment sets its own.

### WEB-T03: Provision the API
Depends on: WEB-T01, WEB-T02, WEB-005, WEB-010, WEB-011, WEB-013, OPS-004, OPS-007, OPS-I01, OPS-I03, OPS-T05, OPS-T07
Acceptance criteria:
1. The `app` module creates an HTTP API with a JWT authorizer that accepts only access tokens issued by the user pool for the dashboard's app client. A request with a missing, expired, or wrongly issued token gets 401 from API Gateway.
2. `GET /health` is the only route that answers with anything without the authorizer. The browser's `OPTIONS` preflight is also let through without it, and returns no content. *(Amended 2026-12-03 after Luke Campbell's review of PR #30.)*
3. The API Lambda runs from the `api` image, has no function URL, and has a timeout of 10 seconds and 512 MB of memory, both variables (WEB-011).
4. CORS allows only the origins in a variable for each environment, and allows the `Idempotency-Key` header. A browser request from another origin is refused. In dev, the origins include the CloudFront domain and `http://localhost:5173`, so the dashboard can run locally against the dev API.
5. The API Lambda's role grants only what this area's Requirements Intake row lists, on named resources.
6. Alarms on API 5xx responses, API Lambda errors, and API latency send to the team's alarm topic (OPS-I04).
Status: Done (2026-12-07). Merged to `main` in PR #30 (2026-12-03), with the browser preflight route added after Luke Campbell's review, called from `infra/envs/dev` (OPS-T03), and applied to dev by Deploy run 47729581038 (2026-12-07), which also built and pushed the `api` image. Its Terraform tests ran in that run's CI (`api.tftest.hcl`, every run passed). Checked against dev on 2026-12-07 with read-only calls and curl (Ryan Fusco for Graham Cohick): criterion 1, an HTTP API whose JWT authorizer has the user pool's issuer and the dashboard client as its only audience; no token and a forged token both get 401; an access token gets 200 on `GET /me`, and ID tokens get 403 as the notes say (AWS-37). An expired token wasn't sent live; expiry is API Gateway's own JWT check. Criterion 2, the only routes without the authorizer are `GET /health` (200) and `OPTIONS /{proxy+}`, whose preflight returns 204 with no body; `$default` uses the authorizer. Criterion 3, the Lambda runs from the `froop-api` image by digest, has no function URL, a 10-second timeout and 512 MB. Criterion 4, CORS allows only the CloudFront address and `http://localhost:5173`, and the `idempotency-key` header; a preflight or request from another origin gets no `Access-Control-Allow-Origin`, so the browser refuses it. Criterion 5, the role grants only what the Requirements Intake row lists, on named resources: table and GSI3 read and write under `USER#*`, read on the catalog source and GSI1, `uploads/` write and delete, list on `uploads/` and `resume/`, `AdminGetUser` on the pool, and read of the signing-key secret; no queue permission, since the match queue doesn't exist yet (WEB-013). Criterion 6, the API 5xx, API latency and API Lambda error alarms each send to the alarm topic. The stage also throttles at 10 requests a second, burst 20. Graham Cohick, the area owner, checked this status and its evidence and confirms it (2026-12-08).
Implementation notes (2026-12-03), confirmed by Graham Cohick (2026-12-06):
- *Clarification (2026-12-06): criterion 1's 401 covers a missing, expired, or wrongly issued token (issuer or audience). A token that is valid but lacks the `openid` scope, such as an ID token, gets API Gateway's 403, as the first bullet says.*
- **Only access tokens pass.** An ID token from the same user pool has the right audience, so the signed-in route also requires the `openid` scope, which only an access token carries. API Gateway answers a token without the scope with 403, not the 401 criterion 1 names. A missing, expired, or wrongly issued token still gets 401.
- **Three routes:** `GET /health` with no authorizer, `OPTIONS /{proxy+}` with no authorizer, and `$default` with the JWT authorizer for everything else. The API code decides which paths exist (WEB-T01).
- **The preflight route was added after review.** A browser's CORS preflight carries no token, and `$default` would have caught it and refused it, so no browser request would have worked. Luke Campbell found this in his review of PR #30, and AWS's CORS guide for HTTP APIs confirms it. The API also answers any `OPTIONS` with 204 and no body, in case API Gateway passes the preflight on.
- **Table access is limited by partition key:** read and write under `USER#*`, and read-only on the one catalog source. This can only be confirmed against the real table; if a key family is missing, that request is denied at run time.
- **The match queue is optional.** `match_queue_arn` is null until Luke Campbell's queue exists. With it set, the role may send to that queue and the Lambda gets `MATCH_QUEUE_URL` (WEB-013). There's no refresh queue, since WEB-015 removed refresh.
- **Not in this task:** `RESUME_BASE_URL` and `CLOUDFRONT_KEY_PAIR_ID` reach the Lambda with WEB-T04, which creates the distribution and the public key.
- **The Dockerfile uses the Lambda base image directly,** like `services/scraper`. It moves onto the shared base image when OPS-T05 builds one. Docker wasn't available where this was written, so the image build is untested.
- **Criterion 3's "no function URL"** is true by inspection: the module declares none. Terraform tests can't assert that a resource is absent.

### WEB-T04: Provision CloudFront for the dashboard and resumes
Depends on: WEB-007, WEB-010, DEL-I01, OPS-I02, OPS-I03, OPS-T04, OPS-T07
Acceptance criteria:
1. One distribution serves the dashboard's static files from the static-site bucket, and `resume/*` from the resumes bucket. Neither bucket can be read directly from the internet.
2. A request for `resume/*` without a valid signed URL is refused. A request with a valid, unexpired signed URL returns the PDF.
3. The distribution has no rule that returns `index.html` for a missing or refused file.
4. The public half of the signing key is registered with the distribution. The private half is only in Secrets Manager.
5. The module outputs the distribution's domain and ID, for the callback URLs, the CORS origins, and the publish step.
Status: Done (2026-12-07). Criterion 2 checked on dev (Live smoke on dev, 2026-12-07 night (tracker AWS-38, AWS-41, AWS-42; commits 75330dd and d096438)): a rendered resume's signed CloudFront link returned 200 `application/pdf`, and the same URL without a signature returned 403. Earlier notes: Merged to `main` in PR #31 (2026-12-03), called from `infra/envs/dev` (OPS-T03), and applied to dev by Deploy run 47729581038 (2026-12-07); its Terraform tests ran in that run's CI (`cloudfront.tftest.hcl`, every run passed). Checked against dev on 2026-12-07 with read-only calls and curl (Ryan Fusco for Graham Cohick): criterion 1, one distribution, default behavior from the static-site bucket and `resume/*` from the resumes bucket, both through origin access control; both buckets block all public access, their policies let only this distribution read (`resume/*` only, on the resumes bucket), and a direct request to either bucket gets 403. Criterion 3, no custom error responses; a missing dashboard file gets 403, not `index.html`. Criterion 4, the key group holds one public key, it matches `infra/envs/dev/signing_public_key.pem`, and it is the API Lambda's `CLOUDFRONT_KEY_PAIR_ID`; the private half is only in Secrets Manager (AWS-10), whose resource policy refuses even the account's admin user. Criterion 5, the deploy used the distribution's ID for the invalidation, and its domain is in the callback URLs and the CORS origins. Criterion 2, first half: an unsigned `resume/*` request gets CloudFront's 403 (`MissingKey`) and a request with a wrong signature gets 403 (`AccessDenied`). **Not Done:** criterion 2's second half, that a valid, unexpired signed URL returns the PDF. No PDF exists yet, and only the API and Notifier can read the key, so it is checked when the Renderer writes one and the dashboard link opens it (AWS-41; Ryan Fusco, after AWS-33, which waits on Luke Campbell's render queue, OPS-Q14).
Implementation notes (2026-12-03), confirmed by Graham Cohick (2026-12-06):
- **Criterion 2 is configuration only.** `resume/*` requires a URL signed with the key group's key, and the dashboard's files don't. That an unsigned request is really refused, and a signed one really returns the PDF, can only be confirmed against a deployed distribution with the private key in Secrets Manager (OPS-014).
- **This module sets the bucket policies** of the static-site and resumes buckets, because each policy names the distribution. A bucket can have one policy, so OPS-T04 must not set one on those two buckets. The policy lets CloudFront read `resume/*` only; the Renderer writes through its own role.
- **The distribution's address is wired in automatically:** it is always a Cognito callback and sign-out URL, a CORS origin of the API, and the API Lambda's `RESUME_BASE_URL`. The variables add to it (localhost in dev). This changes two WEB-T02 tests and two WEB-T03 tests, which now expect the address.
- **The API Lambda also gets `CLOUDFRONT_KEY_PAIR_ID`,** the ID of the registered public key (OPS-014). It's an output too, for the Notifier.
- **The public key comes in as a variable,** `signing_public_key_pem`, from the file OPS-014 commits under `infra/`. A value containing "PRIVATE KEY" is refused.
- **No custom error response** (criterion 3), so a missing file or an expired link is CloudFront's own 403 page.
- **Resume PDFs aren't cached at the edge,** and the dashboard's files use AWS's standard caching policy, so the publish step's invalidation matters (OPS-012).
- **No custom domain or certificate:** the distribution uses its `cloudfront.net` address and the cheapest price class.

## API endpoints

### WEB-T05: Profile and settings (`GET /me`, `PUT /me`)
Depends on: WEB-T01, WEB-003, WEB-008, DB-I05, DB-I01, DB-T01, DB-T02
Acceptance criteria:
1. A student's first `GET /me` creates a Profile with their verified email address from Cognito, and Settings with the defaults in DB-I05. It returns both.
2. Two first requests at the same time create each item once, and both return the same values.
3. A later `GET /me` returns the stored values and writes nothing.
4. `PUT /me` with valid settings replaces the whole Settings item and returns the new values.
5. `PUT /me` is rejected with 400, and changes nothing, when the delivery mode isn't `instant`, `hourly`, or `daily`; when a list has more than 20 terms; when a term is empty or longer than 60 characters after trimming; or when a list repeats a term ignoring case.
6. One student's request never reads or writes another student's Profile or Settings.
Status: Done (2026-12-03). Merged to `main` in PR #33. Its unit tests pass in CI: `ci.yml` ran them on `main` at commit 816d81a.
Implementation notes (2026-12-03), confirmed by Graham Cohick (2026-12-06):
- *Done (2026-12-06): the Requirements Intake row in `build-and-operation/architecture.md` now includes the user pool lookup.*
- **The email address comes from Cognito's `AdminGetUser`,** looked up by the caller's `sub`, so the API still never reads a token (WEB-005). The API Lambda's role gains that one action on this module's user pool, and the Lambda gets `USER_POOL_ID`. Both are added in `infra/modules/app/api.tf` in the same change. This area's Requirements Intake row in `build-and-operation/architecture.md` should gain "look up a user in the user pool".
- **An unverified email address answers 409 `email_not_verified`** and creates nothing. No criterion covers this case. The user pool requires a verified address to sign in, so it shouldn't happen.
- **`PUT /me` from a student with no Profile yet creates the Profile first,** then stores the settings. DB-I05 says a student has a Profile before anything else, and the Notifier needs the email address.
- **Terms are stored trimmed, in the case the student typed.** Repeats are compared ignoring case.
- **Two first requests at once:** both items are written in one transaction, each only if it doesn't exist. The request that loses reads back what the winner stored.
- **Cognito is faked in the tests,** not run through `moto`, so the root `requirements-dev.txt` needs nothing new.
- **`boto3` is now a dependency of the API,** and the image copies `libs/froop_keys`.
- **The dashboard's generated types** now include the `GET /me` response shape.

### WEB-T06: Upload link and experience bank (`POST /uploads`, `GET /experience`, `DELETE /experience`)
Depends on: WEB-T01, EB-I01, EB-I03 (with the EB-019 extension), EB-T01, EB-T02, OPS-T04
Acceptance criteria:
1. `POST /uploads` calls the bank package's `create_upload` with the caller's `sub` and returns its `docId`, `url`, `fields`, and `expiresAt` unchanged. The API builds no upload policy of its own.
2. A file sent with the returned `url` and `fields` is stored at `uploads/{sub}/{docId}.tex`, where `sub` is the caller's. A different key, a different content type, a file over 1 MB, or a link older than 15 minutes is refused.
3. `GET /experience` returns the latest upload's status from the bank package (`none`, `awaiting_file`, `pending`, `parsed`, `parsed_with_unclassified`, `failed`, or `expired`), the reason when it failed, and the current bank when there is one. A failed or expired upload leaves the earlier bank in the response. Every item has `source` and `text` exactly as the package returned them.
4. `DELETE /experience` deletes the bank through the package and returns 204. Repeating it returns 204.
5. The API reads and deletes the bank only through the bank package. No code in the API queries experience items directly.
Status: Done (2026-12-04). Merged to `main` in PR #41 after Luke Campbell's review. Its unit tests pass in CI: `ci.yml` ran them on `main` at commit 2b370e0. The PR also pins `opentelemetry-api` to 1.45.3, because 1.46.0 breaks FastAPI 0.165 on every request.
Implementation notes (2026-12-03):
- **`regenerate: true` is refused with 501 for now,** and nothing is written. WEB-013 says the choice is saved before a link is returned and never dropped silently, and saving it is WEB-T10, which is Blocked. Without it, the API would hand out a link while losing the student's choice. `regenerate: false` and no body work. *(Superseded 2026-12-06: WEB-T10 is Done, so `regenerate: true` writes the upload command and returns the link.)*
- **`POST /uploads` follows WEB-I01's shape,** `{docId, upload: {url, fields}, expiresAt}`, with the package's values unchanged. Criterion 1 lists the same four values without the `upload` wrapper.
- **`GET /experience`:** `docId` is the latest upload's, `reason` is present whenever the package gives one (always for `failed`, and for a `parsed_with_unclassified` upload that says why, EB-027; fixed after Luke Campbell's PR #41 review), and `bank` is present only when there is a current bank, exactly as `get_bank` returns it. The response is sent without reshaping, so nothing in the bank is altered.
- **Criterion 2 is checked on the policy, not by S3.** `moto` doesn't enforce POST policies, so the tests read the policy's conditions (key, content type, size, bucket, 15-minute expiry), as the bank package's own tests do.
- **No IAM or Terraform change was needed.** The API's role already covers `create_upload`, the bank reads, and `delete_bank` (WEB-T03). The image now copies `libs/experience_bank`.
- **Running every folder's tests locally** fails one bank-package test, `test_1_no_other_code_mentions_doc_keys`, because it scans third-party files inside `services/api/.venv`. CI has no virtual environment there, so it passes in CI.

### WEB-T07: Sources and subscriptions
Depends on: WEB-T01, WEB-015, JDM-I01 amendment A, DB-I04 amendment B revision 2, DB-T01, DB-T02
Acceptance criteria (rewritten 2026-12-02 for the fixed Jobicy feed, WEB-015):
1. `GET /sources` returns `catalog` with the one feed, `jobicy.engineering`, and an empty `private`. The feed is marked with whether the caller is subscribed, and carries `lastSuccessAt` and `lastErrorCode`.
2. The feed and its health are read from the Source record (`SOURCE#jobicy.engineering` / `META`). The API never reads the feed's `DISCOVERY` item.
3. `POST /subscriptions/jobicy.engineering` writes the caller's Subscription item with a conditional write and returns 201. A second request returns 409 and writes nothing.
4. `DELETE /subscriptions/jobicy.engineering` removes the caller's Subscription item and returns 204, whether or not the caller was subscribed.
5. Either request with any other `sourceId` returns 404 and writes nothing.
6. `POST /sources`, `DELETE /sources/{sourceId}`, and `POST /sources/{sourceId}/refresh` return 404.
7. One student's request never reads or changes another student's Subscription item.
Status: Done (2026-12-06). Merged to `main` in PR #56, and `ci.yml` runs its tests on `main` (green). The worker creates the backlog work (Graham Cohick's answer on JDM-I01 amendment A, 2026-12-05), so this task writes only the Subscription item and no Work items. The worker seeds the Source record (JDM-T13, PR #44).
Implementation notes (2026-12-06), confirmed by Graham Cohick (2026-12-06; the WEB-I01 clarifications are recorded on the `GET /sources` entry in `architecture.md`):
- **`lastSuccessAt` is answered as an ISO 8601 UTC string.** The worker stores epoch seconds on the Source record (DB-I04 amendment B revision 2), and WEB-I01 doesn't name a format. The other times the API returns (`createdAt`, `appliedAt`) are ISO strings, so the dashboard gets one format.
- **Before the worker creates the Source record,** `GET /sources` still lists the feed, with the display name `Jobicy engineering`, provider `jobicy`, and no health fields. The page is usable on a fresh deployment.
- **The subscription's `createdAt`** is the API's clock, in ISO 8601 UTC (DB-I04 "Subscription": `sourceId`, `createdAt`). The API writes the keys through `froop_keys.subscription`, so GSI1 lists the caller under the feed's subscribers.
- **A repeated `POST` is 409 with code `already_subscribed`.** WEB-I01 names only the status.
- **The shared request-handling tests no longer list built routes** (`services/api/tests/test_request_handling.py`). They find the still-unbuilt routes from the handlers, and use `POST /matches/{postingKey}/regenerate` (unbuilt until WEB-T10) wherever a test needs a stub handler. Building a route then needs no edit there. The same change is in the WEB-T08 and WEB-T09 branches, so the three merge in any order without conflicts in that file. The branches also add their store getter (`deps.py`), response models (`models.py`), and imports (`routes.py`) in different places in those files, so the WEB-T07, WEB-T08, and WEB-T09 branches merge into `main` in any order with no conflict (checked by merging all three, with WEB-T15 and DB-T01's PR #63, in two orders).
- **The dashboard's generated types were regenerated** (`web/src/api-types.gen.ts`) for the `GET /sources` response. `npm run generate:types` fails on Node 24 on Windows (`spawnSync` of `openapi-typescript.cmd`, EINVAL); the types were generated by running the same two commands by hand.

### WEB-T08: Matches feed and one match (`GET /matches`, `GET /matches/{postingKey}`)
Depends on: WEB-T01, WEB-T04, WEB-006, WEB-007, DB-I03, DB-I04, DEL-I01, DB-T01, DB-T02
Acceptance criteria:
1. `GET /matches` returns the caller's matches newest first, 25 to a page by default and at most 100. A `limit` outside 1 to 100 is rejected with 400.
2. Following `nextCursor` from page to page returns every match exactly once. The last page has no `nextCursor`. A cursor that is malformed, or that was issued to another student, is rejected with 400. The cursor encodes the GSI3 position, and the API rejects it unless its `GSI3PK` equals the caller's own `USER#{sub}#MATCHES`; no signing secret is needed.
3. `GET /matches/{postingKey}` returns the match's own copy of the posting, its delivery state, and `appliedAt`. For a match that doesn't exist or belongs to another student it returns 404.
4. When `renderStatus` is `rendered`, the response has a signed link to the current resume that works and that expires 15 minutes after it was issued. For any other status, `resume` is null and `renderReason` is returned.
5. `earlierResumes` lists every other PDF under `resume/{sub}/{postingKey}/`, each with its own signed link.
6. Every signed path starts with `resume/{sub}/`, using the caller's `sub`. No request field can change the path that is signed.
7. The signing key is read from Secrets Manager the first time a link is signed and kept for the life of the Lambda instance. If the key is missing, that request fails with an error and the next request tries again; a missing key is never cached (OPS-014). The link's `Key-Pair-Id` comes from `CLOUDFRONT_KEY_PAIR_ID`.
8. `GET /matches/{postingKey}` returns `regenerating: true` while the match has an active regeneration request, and `false` otherwise (DB-I04 amendment A).
Status: Done (2026-12-06). Criteria 1 to 7 merged to `main` in PR #62. Criterion 8 (`regenerating`, true while the match has an `activeRegenerationRequestId`) merged with WEB-T14 in PR #71, once DB-I04 amendment A was Accepted; its test is no longer skipped. `ci.yml` runs the tests on `main` (green).
Implementation notes (2026-12-06), confirmed by Graham Cohick (2026-12-06; the WEB-I01 clarifications are recorded in `architecture.md`, on the error rule and the two `GET /matches` entries):
- **DB-Q11 is decided (Luke Campbell, 2026-12-06, DB-T01 PR #63): a match carries top-level `title`, `company`, and `location`, and GSI3 projects them.** The feed works both before and after PR #63 and the Matcher change (JDM-T07) reach an environment, with no change when they do. `read_display_fields` in `services/api/froop_api/matches.py` takes each GSI3 item's own `title`, `company`, and `location` when all three are present, and makes one `BatchGetItem` for `postingSnapshot.title`, `company`, and `location` only for the page's other items (matches created before the Matcher copies the fields, or an index that doesn't project them yet). A page whose items all carry the fields makes no second read. Nothing depends on PR #63's code: its tests build the table from the shared definition, adding the three attributes to GSI3 when they aren't there yet. When every deployed match carries the fields, the fallback (`_read_snapshot_fields`) can be deleted.
- **The cursor** is the GSI3 position (`PK`, `SK`, `GSI3PK`, `GSI3SK`) as base64url JSON. The API rejects it with 400 `invalid_cursor` unless every part is well formed and both `GSI3PK` and `PK` belong to the caller. The page query asks DynamoDB for one more item than the page, so a last page that is exactly full has no `nextCursor`.
- **Links are signed with `cryptography`, a new dependency of the API** (`cryptography==51.0.0`, the version `services/notifier` already pins), with botocore's `CloudFrontSigner`. Graham Cohick accepted the dependency (2026-12-06). Signing is `services/api/froop_api/signing.py`; the key is read lazily and never cached when missing (criterion 7).
- **A missing or unreadable signing key, or an S3 listing failure, answers 500 `internal_error`** with no detail. This is the generic 500 the API already gives for any unhandled error. WEB-I01's error rule now names 500 (amended 2026-12-06, Accepted by Graham Cohick). Criterion 7 says only that the request fails with an error.
- **The link lifetime is the environment variable `RESUME_LINK_TTL_SECONDS`, default 900** (WEB-007, 15 minutes). Terraform doesn't set it. The other settings are the ones WEB-T03 and WEB-T04 already pass: `TABLE_NAME`, `RESUMES_BUCKET`, `SIGNING_KEY_SECRET_ARN`, `CLOUDFRONT_KEY_PAIR_ID`, `RESUME_BASE_URL`.
- **The current resume is the match's stored `pdfKey`,** used only when `renderStatus` is `rendered`; the generation in the response is read from the key's file name (`g{generation}.pdf`). A `pdfKey` that isn't a generation file in `resume/{sub}/{postingKey}/` is never signed (500). `earlierResumes` lists the other `g{n}.pdf` files in that folder, newest generation first; other files are ignored. When the match has no current resume, every PDF in the folder is listed as earlier.
- **The posting in `GET /matches/{postingKey}` is `{title, company, location, applyUrl, description}`** from the match's own `postingSnapshot`, with empty strings for anything missing. The snapshot's `attribution` (JDM-Q11, shown in emails) isn't returned: no Accepted decision requires the dashboard to show it, so adding it is a Proposed WEB-I01 amendment, recorded as WEB-Q10 and not built.
- **The shared request-handling tests no longer list built routes** (`services/api/tests/test_request_handling.py`). They find the still-unbuilt routes from the handlers, and use `POST /matches/{postingKey}/regenerate` (unbuilt until WEB-T10) wherever a test needs a stub handler. The same change is in the WEB-T07 and WEB-T09 branches, so the three merge in any order without conflicts in that file. The branches also add their store getter (`deps.py`), response models (`models.py`), and imports (`routes.py`) in different places in those files, so the WEB-T07, WEB-T08, and WEB-T09 branches merge into `main` in any order with no conflict (checked by merging all three, with WEB-T15 and DB-T01's PR #63, in two orders). `test_upload_and_bank.py`'s "no upload policy" scan skips `signing.py`, which signs CloudFront links, not uploads.
- **The dashboard's generated types were regenerated** for both responses.

### WEB-T09: Mark a match as applied
Depends on: WEB-T01, DB-I04, DB-T01, DB-T02
Acceptance criteria:
1. `PUT /matches/{postingKey}/applied` sets `appliedAt` on the caller's match and returns it.
2. Repeating the `PUT` returns the first `appliedAt` and doesn't change it.
3. `DELETE /matches/{postingKey}/applied` clears it and returns 204, whether or not it was set.
4. Both return 404 for a match that doesn't exist or belongs to another student, and neither creates a match.
5. Neither changes any other attribute of the match, including its delivery state.
Status: Done (2026-12-06). Merged to `main` in PR #58, and `ci.yml` runs its tests on `main` (green).
Implementation notes (2026-12-06), confirmed by Graham Cohick (2026-12-06; the WEB-I01 clarification is recorded on the `PUT /matches/{postingKey}/applied` entry in `architecture.md`):
- **`PUT` writes `appliedAt` with a condition** that the match exists and `appliedAt` isn't set. When the condition fails, one consistent read tells a repeat (return the stored first time, no write) from a missing match (404). `DELETE` removes `appliedAt` with the condition that the match exists, so neither call creates a match.
- **`appliedAt` is the API's clock** in ISO 8601 UTC (`YYYY-MM-DDTHH:MM:SSZ`), the same format as `createdAt` on Profile.
- **A `postingKey` that isn't a valid key** (the `froop_keys` pattern) answers 404, the same as a missing match.
- **The shared request-handling tests no longer list built routes** (`services/api/tests/test_request_handling.py`). They find the still-unbuilt routes from the handlers, and use `POST /matches/{postingKey}/regenerate` (unbuilt until WEB-T10) wherever a test needs a stub handler. Building a route then needs no edit there. The same change is in the WEB-T07 and WEB-T08 branches, so the three merge in any order without conflicts in that file. The branches also add their store getter (`deps.py`), response models (`models.py`), and imports (`routes.py`) in different places in those files, so the WEB-T07, WEB-T08, and WEB-T09 branches merge into `main` in any order with no conflict (checked by merging all three, with WEB-T15 and DB-T01's PR #63, in two orders).
- **The dashboard's generated types were regenerated** for the `PUT` response.

### WEB-T10: Regeneration requests
Depends on: WEB-T06, WEB-T08, WEB-013, JDM-I05, DB-I04 (with its regeneration amendment), WEB-Q08
Acceptance criteria:
1. `POST /uploads` with `regenerate: true` writes the upload-regeneration work record for the new `docId` before it answers. With `regenerate` false or absent, no work record is written.
2. If the work record can't be written, `POST /uploads` answers with an error and returns no upload link.
3. `POST /matches/{postingKey}/regenerate` without an `Idempotency-Key` header, or with one that isn't a UUID, returns 400 and writes nothing.
4. With a valid key, for the caller's own match, it writes the work record and claims the match's active request in one write, and returns 202 with the key as `requestId`. For a match that doesn't exist or belongs to another student it returns 404.
5. The same key again for the same match returns the same 202 and `requestId`, and writes nothing new.
6. A different key while a request is still active for that match returns 409 and starts nothing. A key already used for another match returns 409.
7. When sending the work to the queue fails after the record is written, the request still returns 202, and the work record remains for the dispatcher to pick up.
8. While the match's `renderStatus` is `pending`, it returns 409 with code `render_in_progress` and writes nothing (DB-I04 amendment A).
Status: Done (2026-12-06). Merged to `main` in PR #70, after the key builders in PR #69, and `ci.yml` runs its tests on `main` (green). DB-I04 amendment A was Accepted on 2026-12-06 (Luke Campbell, PR #65). Built in `services/api/froop_api/regeneration.py`. The tests in `tests/test_regeneration.py` run against moto with the shared table and the real bank package. Breaking the upload command, the write-failure error, the key check, the replay check, the re-read before refusing a busy match, the reused-key check, best-effort sending, either render check, the generation guard, the generation of a match that has none, or the 404 each fails a test.
Implementation notes (2026-12-06), confirmed by Graham Cohick (2026-12-07):
- **A key reused for another match is 409 with code `idempotency_key_reused`.** Graham Cohick confirmed it and added the code to WEB-I01 (2026-12-06). This is a clarification, not a new status.
- **The key is a UUID in any standard spelling and is used lower-case** (the key builder requires lower case), so `requestId` is the lower-case form. A dashboard that sends `crypto.randomUUID()` gets back exactly what it sent.
- **A failed command write on upload is a 500 `internal_error` with no link** (criterion 2). The upload record is already written and expires by itself (EB-019), as WEB-013 says.
- **Admission reads first, then writes once.** The API reads the request-key item (a replay or a reused key) and the match (404, 409 `regeneration_in_progress`, 409 `render_in_progress`). It then writes the three items in one transaction, conditional on the match's `generation` being what it read, so a concurrent change makes it read again (at most 3 times) instead of writing over it.
- **Work items carry DB-I04's base fields** as the Matcher's own work does (`state=pending`, `createdAt`, `attemptCount=0`, `leaseGeneration=0`), plus amendment A's fields. `requestedAt` and `createdAt` are epoch seconds, like the Matcher's.
- **Sending is best effort and optional.** After the write commits, `{schemaVersion: 1, sub, workId}` goes to `MATCH_QUEUE_URL` (JDM-I02). A failed send is logged as `match_queue_send_failed` with the work ID, not the `sub`. Until `infra/envs/dev` wires `match_queue_arn` and `match_queue_url` into the app module, there is no queue and work waits for the dispatcher's recovery scan (JDM-004).
- **Sent commands are stamped (added 2026-12-06 after WEB-T10 was Done; merged to `main` in PR #76 on 2026-12-06 after Luke Campbell's and Ryan Fusco's reviews).** Once SQS accepts a reference, the API sets `matchQueueSentAt` on the command with a conditional update: only while it is still `pending`, has no marker, and its `leaseGeneration` is still 0 (Luke Campbell's addition, 2026-12-06: the API sends only the first reference, so an acknowledgement that arrives after the Matcher claimed and requeued the command doesn't stamp it). This is the DB-I04 amendment A send-marker extension, which Luke Campbell proposed so recovery (JDM-T09) can tell sent regeneration work from unsent. It is Accepted (2026-12-06) by Graham Cohick, Luke Campbell, and Ryan Fusco, as recorded in `database/architecture.md`. A failed stamp is logged as `match_queue_stamp_failed` with the work ID and not the `sub`, and the request still returns 202. JDM-T09 waits for the target document to become current and clears the marker when requeuing the command.
- **Tests that share files:** `test_request_handling.py` now lists `POST /matches/{postingKey}/regenerate` as built (400 without a key). Ryan Fusco's WEB-T07, WEB-T08, and WEB-T09 branches use that route as their example of an unbuilt one, so whichever merges after this needs another example, or none once every route is built.

## Dashboard

### WEB-T11: Dashboard shell and sign-in
Depends on: WEB-002, WEB-009, WEB-010
Acceptance criteria:
1. A student who isn't signed in is sent to the hosted UI. After signing in, they return to the dashboard signed in.
2. Sign-in uses the authorization code flow with PKCE. No token appears in a URL.
3. Every API request carries the access token. When the API answers 401, the dashboard sends the student to sign in again.
4. The dashboard calls `GET /me` each time it loads, before showing any screen.
5. The five screens in WEB-009 are reachable by hash-based routes, and reloading the page on any of them shows the same screen.
6. Signing out clears the tokens and returns the student to the hosted UI.
7. The API's address and the Cognito settings come from build settings. None is written in the source.
8. The dashboard is built with Vite, React, and TypeScript, and signs in with `oidc-client-ts` (WEB-014). It has no router library and doesn't use Amplify.
9. The types for every WEB-I01 request and response are generated with `openapi-typescript` from the API's OpenAPI schema, never written by hand (WEB-014 amendment).
Status: Done (2026-12-07: a real student account signed in to the deployed dashboard on dev through the Cognito hosted UI and reached the dashboard; the last open item). Earlier notes: In Progress. Built and merged to `main` in PR #8 (2026-12-03): `web/`, with 44 unit tests passing locally, a clean type-check, and a production build. Ryan Fusco added a fix before merging: sign-in now finishes once when React's StrictMode starts the page twice. Fixes from checking the screens in a browser merged in PR #75. Since 2026-12-06 `ci.yml`'s dashboard job (OPS-T06, PR #61) ran the dashboard's lint, type check, tests, and build on `main` at commit cfb2946 (green). Not Done: sign-in hasn't been tried against a real Cognito user pool, which needs dev deployed. Graham Cohick, the area owner, checked this status and its evidence and confirms it (2026-12-08).
Implementation notes (2026-12-02), confirmed by Graham Cohick (2026-12-06):
- *Update (2026-12-06): the last bullet is out of date. `GET /me` has been built since WEB-T05 (PR #33).*
- **The generated types cover requests but few responses yet.** WEB-T01's handlers are placeholders with no response shapes, so `GET /me`'s response is untyped until WEB-T05. Regenerating the types is part of each later API task.
- **A small script was added to the API folder,** `services/api/dump_openapi.py`, which prints the schema for `npm run generate:types`.
- **Tokens are kept in `sessionStorage`,** so they are gone when the tab closes. The token is not renewed silently: when it expires, the next API call answers 401 and the student signs in again.
- **Sign-out** clears the stored tokens, then goes to the hosted UI's `/logout` address, which isn't in Cognito's OIDC metadata and is built from the hosted UI's domain.
- **Versions:** TypeScript 5 and Vite 7, not the newest majors. `openapi-typescript` 7 fails on TypeScript 7, and the test runner that works on Node 23 (Vitest 3) needs Vite 7.
- **`GET /me` failing** shows an error with "Try again" and no screen. Until WEB-T05 builds `GET /me`, the real API answers 501 there, so a deployed dashboard would show that error.

### WEB-T12: Resume screen
Depends on: WEB-T11, WEB-T06, WEB-T10
Acceptance criteria:
1. The student can choose one `.tex` file and upload it. A file with another extension is refused before any request is made.
2. The upload form offers "keep my existing resumes" (selected by default) and "regenerate resumes for my existing matches", and sends the choice with `POST /uploads`.
3. The file is sent to the returned `url` with the returned `fields`. The screen then checks `GET /experience` until the status is no longer `awaiting_file` or `pending`, and shows the parsed bank or the failure reason. A file S3 refuses, such as one over 1 MB, is reported to the student at once.
4. The bank is shown grouped by section, using each item's `text` exactly as returned.
5. A bank parsed with unclassified sections (`parsed_with_unclassified`) shows those sections, marked as not yet classified, and tells the student that nothing retries them automatically and that uploading the file again tries again (EB-020).
6. Deleting the bank asks for confirmation first, and afterwards the screen shows that there is no bank.
Status: Done (2026-12-06). Merged to `main` in PR #68, with fixes in PR #75, and `ci.yml`'s dashboard job (OPS-T06, PR #61) ran the dashboard's lint, type check, tests, and build on `main` at commit cfb2946 (green). While it was In Progress: started while WEB-T10 is still In Progress, because Luke Campbell asked Graham Cohick to build WEB-T12 and WEB-T14 (2026-12-06). Built in `web/src/screens/Resume.tsx` on branch `WEB-T12-resume-screen` (PR #68), with 17 new tests in `Resume.test.tsx` (90 in `web/` with `main`'s screens), a clean type-check, and a production build. Breaking the extension check, the default choice, polling, the use of `text`, the unclassified sections, the delete confirmation, the field order sent to S3, the too-large message, or the separate status-read failure each fails a test. Once the file has reached S3, a failed status read says the file was uploaded and offers "Check again", which reads the status without sending the file again: a second upload with regenerate chosen would start a second regeneration. Merges after WEB-T10 (PR #70), which accepts `regenerate: true`. Not Done until then and until CI runs the dashboard's tests.
Implementation notes (2026-12-06), confirmed by Graham Cohick (2026-12-07):
- **"Regenerate" needs WEB-T10 (PR #70), so this merges after it.** The screen has no special case for the 501 the API gave before WEB-T10. If `POST /uploads` fails, no link was returned (WEB-013), nothing was sent, and the screen says to try again.
- **The bank's shape is written in `web/src/screens/bank.ts`,** because the API's schema types `bank` only as an object (it passes `get_bank` through unchanged). The tests render `libs/experience_bank/contracts/get_bank.example.json`, so a change to EB-I03's shape fails here.
- **The file goes to S3 after every returned field,** as S3's POST policy requires. A refusal is shown at once: "over 1 MB" for S3's `EntityTooLarge`, a general message otherwise.
- **Polling** checks `GET /experience` every 2 seconds, also on load when an earlier upload is still being read. It stops when the status settles or the screen closes. EB-021 turns a stuck upload into `failed` after 10 minutes, so it can't run forever.
- **Failure reasons** in words for `too_large`, `not_utf8`, `dangerous_command`, and `timeout` (the parser's and EB-021's codes); any other code is shown as is. A failed or expired upload says the earlier resume is still in use when there is one.
- **Unclassified sections** are listed with their heading and text, marked "(not yet classified)", with EB-027's reason in words when the API gives one.
- **Deleting** asks in the page, not with a browser dialog, and says Froop stops matching until the student uploads again.
- **`App.tsx` passes `api` to the screen,** as the WEB-T13 (#67) and WEB-T15 (#60) branches do; whichever merges later needs a one-line merge.

### WEB-T13: Sources screen
Depends on: WEB-T11, WEB-T07
Acceptance criteria (rewritten 2026-12-02 for the fixed Jobicy feed, WEB-015):
1. The screen shows the one feed with its name, whether the student is subscribed, when it was last checked, and its last error if there is one.
2. The screen says that listings come from Jobicy.
3. The student can subscribe and unsubscribe, and the screen shows the new state without a page reload.
4. A 409 from subscribing is shown as "already subscribed", not as an error.
5. The screen has no way to add a board, delete a source, or refresh.
Status: Done (2026-12-06). Merged to `main` in PR #67, and `ci.yml`'s dashboard job (OPS-T06, PR #61) ran the dashboard's lint, type check, tests, and build on `main` at commit cfb2946 (green). While it was In Progress: Built in `web/src/screens/Sources.tsx` on branch `WEB-T13-sources-screen`, stacked on WEB-T07's branch (PR #56) because it calls WEB-T07's endpoints; it merges after #56. 11 new tests in `Sources.test.tsx` and 2 in `api.test.ts` (57 in `web/`) pass, with a clean type-check and build. Breaking the 409 handling, the busy-button guard, the state update, the last-error line, or adding a Refresh button each fails a test.
Implementation notes (2026-12-06), confirmed by Graham Cohick (2026-12-07):
- **Disabled while saving.** The Subscribe or Unsubscribe button is disabled while its request is out, so two clicks can't race (the issue Luke Campbell raised on the Settings screen, PR #60).
- **A failed change keeps the old state** and shows an error. A 401 shows nothing, because the API client has already sent the student to sign in.
- **"Last checked" is shown in the student's own time zone** from the API's ISO 8601 `lastSuccessAt`, and as "Not checked yet" when it's null. The last error shows the API's `lastErrorCode` as is: WEB-I01 defines no wording for the codes.
- **`pathWith` in `api.ts`** fills `{sourceId}` in the schema path and URL-encodes it, so `request` still checks the method against the generated types. WEB-T08 to WEB-T10 can use it for `{postingKey}`.
- **`App.tsx` now passes `api` to the screen,** as WEB-T15's branch (PR #60) does. The two branches change the same lines, so whichever merges second needs a one-line merge.

### WEB-T14: Matches and Match screens
Depends on: WEB-T11, WEB-T08, WEB-T09, WEB-T10
Acceptance criteria:
1. The Matches screen lists matches newest first and loads the next page on request until there are none left.
2. The Match screen shows the posting details, a link to apply, and the delivery state.
3. When the resume is rendered, the screen offers a link that opens the PDF. When it isn't, the screen shows the status and reason and no link.
4. Earlier resumes are listed, each with its own link.
5. A link that has expired is replaced by asking the API for a fresh one. The student isn't shown an error page.
6. "Mark as applied" and "unmark" update the screen from the API's response.
7. "Regenerate" sends a new `Idempotency-Key` for each press and reuses it when retrying that press. It shows that a request is running. On 409 `regeneration_in_progress` it tells the student one is already running; on 409 `render_in_progress` it tells the student the resume is still being made and to try again shortly.
8. While `regenerating` is true, the Match screen shows "Regenerating…" next to the current resume and disables the Regenerate button.
Status: Done (2026-12-06). Merged to `main` in PR #71, with fixes in PR #75, and `ci.yml`'s dashboard job (OPS-T06, PR #61) ran the dashboard's lint, type check, tests, and build on `main` at commit cfb2946 (green). While it was In Progress: started at Luke Campbell's request. Built in `web/src/screens/Matches.tsx` and `Match.tsx` on branch `WEB-T14-matches-screens`, which merges WEB-T08 (#62), WEB-T09 (#58), and WEB-T10 (#70, on #69) because the screens call their endpoints; it merges after them. 29 new tests in `Matches.test.tsx`, `Match.test.tsx`, and `api.test.ts` (72 in `web/`) pass, with a clean type-check and build. Breaking paging, appending, cursor encoding, the rendered check, the expiry check, key reuse on retry, a new key per press, the disabled button, the applied time, polling, or the 409 wording each fails a test.
Implementation notes (2026-12-06), confirmed by Graham Cohick (2026-12-07):
- **WEB-T08 criterion 8 is built here,** because criterion 8 of this task needs it: `GET /matches/{postingKey}` returns `regenerating` (true while `activeRegenerationRequestId` is set), as WEB-I01 already says. The skipped test in `test_matches.py` is now a real one. If #62 builds it first, this branch takes #62's version.
- **Expired links (criterion 5):** a link within 30 seconds of its `expiresAt` isn't followed. The screen asks `GET /matches/{postingKey}` again and opens the fresh link for the same generation, with no error shown.
- **Regenerate (criterion 7):** each press gets a new `crypto.randomUUID()`. If a press gets no answer, or a 5xx, **Try again** resends it with the same key. Pressing Regenerate again starts a new press with a new key. A 202 or 409 ends the press. While regenerating, the screen checks the match every 10 seconds until `regenerating` is false.
- **The API client takes extra headers** (`api.request(method, path, body, headers)`), for `Idempotency-Key`. A caller's header never replaces the token.
- **One posting key at a time.** App keys the Match screen by `postingKey`, and the screen also clears its match when the key changes and drops any answer (load, poll, applied, regenerate, fresh link) for a key it no longer shows. So the job on screen and the job a button acts on can't differ. A 409 `idempotency_key_reused` says no new resume was started for this job, and doesn't show the match as regenerating.
- **Checked in a browser (2026-12-06), against the real API handler with moto as AWS; sign-in, the S3 upload, parsing, and rendering were stood in for.** Every screen's flows worked. Five small problems are fixed on branch `WEB-T14-browser-check-fixes`: the Match screen kept saying a new resume was being made after it had arrived; a match that doesn't exist offered "Try again"; the Resume screen's file box still showed the uploaded file after the screen had let go of it; its "will regenerate once it has read this file" line stayed after the file was read; and at phone width the top navigation ran off the screen (the header now wraps).
- **`pathWith` in `api.ts` is the same code as WEB-T13's branch (#67),** so the two merge cleanly. The matches feed's opaque cursor is URL-encoded into `?cursor=`.
- **WEB-T11's tests changed in two places:** the Match screen test checks that the screen asks for its match (the placeholder's test ID is gone), and the "shapes are declared only in the generated file" rule now forbids declaring API fields rather than naming them. That's the same rule as WEB-T15's branch (#60).

### WEB-T15: Settings screen
Depends on: WEB-T11, WEB-T05
Acceptance criteria:
1. The screen shows the student's delivery mode and the three filter lists from `GET /me`.
2. The student can change the delivery mode, and add and remove terms in each list.
3. The form stops a list at 20 terms and a term at 60 characters, before any request is made.
4. Saving sends the whole settings object with `PUT /me`. A 400 from the API is shown as a message, and the form keeps what the student entered.
5. The screen tells the student that an empty "title includes" list matches every posting.
Status: Done (2026-12-06). Merged to `main` in PR #60, and `ci.yml`'s dashboard job (OPS-T06, PR #61) ran the dashboard's lint, type check, tests, and build on `main` at commit cfb2946 (green).
Implementation notes (2026-12-06), confirmed by Graham Cohick (2026-12-06):
- **The screen loads its own copy with `GET /me`** when it opens, through `api.request`, rather than reusing the shell's call. The shell's `GET /me` (WEB-T11 criterion 4) stays as it is and its result isn't shared. This costs one extra request when the student opens Settings.
- **The form also refuses an empty term and a repeat (ignoring case)** before any request, the two other cases the API answers 400 for (WEB-T05 criterion 5). At 20 terms the list's add controls are switched off, and the input stops at 60 characters.
- **After a successful save the screen shows what `PUT /me` returned** (terms trimmed, as stored).
- **`web/src/project.test.ts` rule for "the only place shapes are declared" now checks declarations, not names, and has no exception for any file.** The old check forbade the words `deliveryMode`, `titleIncludes`, `renderStatus`, and `postingSnapshot` anywhere outside the generated file, which no settings form can meet, because it has to read and write those fields. The rule's purpose (WEB-T11 criterion 9) is that no shape is written by hand, so the check now forbids a type annotation on any of those fields (`deliveryMode: string`, `titleIncludes: string[]`) in every shipped file, and a second test requires `Settings.tsx` to import its types from the generated file and declare no `interface`. `Settings.tsx` takes `MeOut` and `SettingsBody` from `api-types.gen.ts`, and derives the names of the list fields from `SettingsBody` rather than redeclaring them.
- **Delivery mode** is three radio buttons, with the labels `Instant`, `Hourly digest`, and `Daily digest`.

### WEB-T16: Build and publish the dashboard in CI
Depends on: WEB-T11, WEB-T04, OPS-012, OPS-005, OPS-T06
Acceptance criteria:
1. A pull request that changes the dashboard runs its lint, unit tests, and build, and can't be merged if any fails.
2. A push to `main` builds the dashboard with the dev environment's settings, taken from Terraform outputs, uploads the build to the static-site bucket, and invalidates CloudFront.
3. After a deploy, the dashboard served from CloudFront is the newly built version.
4. *Removed (2026-12-06, WEB-Q09).* There is no prod environment: OPS-013 deploys only dev. The number is kept so the other criteria keep theirs.
5. No AWS key is stored in GitHub. The workflow uses OIDC.
6. A pull request that changes the API or the dashboard regenerates the TypeScript types from the API's OpenAPI schema and fails if they differ from the committed ones (WEB-014 amendment).
Status: Done (2026-12-09). Protect main requires the dashboard lint, test and build job on PRs. This completes criterion 1. Earlier verification: criterion 6 is Done: merged to `main` in PR #66 after Luke Campbell's review, and the check passed on `main` at commit 561163d. `.github/workflows/api-types.yml` regenerates the types on any pull request or push to `main` that changes `services/api/`, `libs/`, or `web/`, and fails if they differ from the committed file. It's a separate workflow so it doesn't collide with OPS-T06's rewrite of `ci.yml` (PR #61); it can move into that file's dashboard job later. Checked locally in a clean Python environment: it passes on `main` and fails when a response model gains a field without regenerating. Criterion 1's lint (2026-12-06, branch `WEB-T16-dashboard-lint`): `web/` has `npm run lint`, which is ESLint with the recommended JavaScript and TypeScript rules and both React hooks rules, and fails on any warning. The generated types file is left out. It found one problem, a missing effect dependency in `Matches.tsx`, which is fixed. Update (2026-12-06): PR #61 merged, with `npm run lint` in the dashboard job (added by Luke Campbell after Graham Cohick's review), and `ci.yml`'s dashboard job (OPS-T06, PR #61) ran the dashboard's lint, type check, tests, and build on `main` at commit cfb2946 (green). So criterion 1 is built except its "can't be merged" part, which is the required check (Luke Campbell's repository setting, OPS-T13). `deploy.yml`'s `dashboard` job is built for criteria 2 and 5, but it hasn't run: the first Deploy run on `main` failed at the AWS sign-in step of the images job (Ryan Fusco's fix, PR #78, has since merged), so nothing was published by that run. Criterion 3 (the served dashboard is the new build) isn't built. Update (2026-12-07, checked by Ryan Fusco for Graham Cohick): Deploy run 47729581038 passed every job, and its `dashboard` job built with dev's Terraform outputs (API URL, issuer, client ID, hosted UI domain), synced `web/dist` to the static-site bucket and invalidated CloudFront, through OIDC with no stored key, so criteria 2 and 5 are met on `main`. Criterion 3 is met by evidence: after the next deploy (run 47732037448), the `index.html` CloudFront serves has the same ETag and last-modified time as the one that run uploaded, and it loads the bundle that run built (`assets/index-DXdXVj3z.js`); there was no automated post-deploy check at that point. Update (2026-12-07): PR #87 merged, so every build writes `version.json` with its commit and `deploy.yml`'s `dashboard` job runs `web/scripts/served-version.mjs` after the invalidation. It ran for real in Deploy run 47952594382 on `main` at commit 1df4754: the step "Verify the served dashboard commit" passed, and its log reads "The dashboard serves commit 1df4754dc907f2d124db3c4a81befd9af72975a3 (read 1)". So criterion 3 is now checked by every Deploy run, and a deploy that leaves an older build served fails. **Still not Done:** criterion 1's "can't be merged", the required check on `main` (AWS-16, OPS-T13; Luke Campbell's repository setting). The repository has no rulesets, and branch protection on `main` couldn't be read with Ryan Fusco's access.
Follow-up PR #87 automates criterion 3. CI checks the built version file, and the deploy workflow verifies the commit served by CloudFront after invalidation. The earlier manual live verification remains valid.

### WEB-T17: Show the posting's attribution
Depends on: WEB-T08, WEB-T14, WEB-Q10 (answered 2026-12-07), JDM-Q11 (the match copy carries `attribution`)
Acceptance criteria:
1. `GET /matches/{postingKey}` returns `posting.attribution` from the match's own `postingSnapshot`, as a string, and an empty string when the copy has none.
2. The generated TypeScript types include the new field (WEB-014 amendment, WEB-T16 criterion 6).
3. The Match screen shows "Listing via {attribution}" beside the apply link when `attribution` isn't empty, and shows nothing for it when it is.
Status: Done (2026-12-07). Merged to `main` in PR #85; CI passed on `main` at commit 7d0997d. Added 2026-12-07 for WEB-Q10. Accepted by: Graham Cohick (2026-12-07). Built in `services/api/froop_api/matches.py` and `models.py` (`PostingOut.attribution`), the regenerated `web/src/api-types.gen.ts`, and `web/src/screens/Match.tsx`, which replaces its fixed "(listing from Jobicy)" with the match's own attribution. Two new tests in `services/api/tests/test_matches.py` (criterion 1) and two in `web/src/screens/Match.test.tsx` (criterion 3); `api-types.yml` checks criterion 2.
