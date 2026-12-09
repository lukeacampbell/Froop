# Delivery Implementation Plan

Owner: Ryan Fusco.
Date: 2026-11-19, revised 2026-12-05. Phase: 2. Implementation (since 2026-12-02). State: Draft.

This plan builds the design in `architecture.md`: decisions DEL-001 to DEL-027 (Accepted, except DEL-012, which is superseded) and interface DEL-I01 (Accepted). It consumes JDM-I03 (the render message) and EB-I03 (the bank package). DEL-T01 to DEL-T07 are merged to `main` (PRs #21 to #27 and #40); each task's status says what's left.

**What the statuses mean here.** `Planned` means everything the task depends on is Accepted. `Blocked` means a named decision or interface still needs agreement before the task can be built. It doesn't mean the task was tried and failed.

**Order.**
1. **Prove the TeX image first** (DEL-T01 criterion 5), before anything else in this area. It's the riskiest part of the project: if `pdflatex` can't run in a Lambda container, no resume is ever made. Then the template, safe compile, and page fitting (T01 to T03), which are pure logic.
2. The Renderer (T04) and the Notifier (T05, T06) follow once the shared database contracts are agreed.
3. The infrastructure (T07) comes last.

**Tests.** Each task includes unit tests for its acceptance criteria in Phase 2. The synthetic sample resumes from EB-T08, the banks parsed from them, and sample render messages are shared by T01 to T04. Tests that cross areas, such as a match that ends in an email, belong to the Phase 3 test plans.

| Waiting on | Tasks it blocks |
|---|---|
| A CI job that runs the Renderer's TeX tests in its image (DEL-T07's image build, or OPS-T06) | T01 to T03 |
| OPS-T03 calling the `resumes` module from `infra/envs/dev`, JDM-T10's render queue, and the dev deploy | T07 |

## Building the resume

**Dependency update (2026-11-23):** DB-I01, DB-I03, DB-I05, every OPS decision, and OPS-I01 to I05 are Accepted. DB-I02 is Accepted too (2026-11-23), so nothing in this area waits on an agreement.

### DEL-T01: The Froop resume template
Depends on: DEL-001, DEL-006, EB-015
Acceptance criteria:
1. One template defines the layout and every macro in `supported_templates()`, which currently means Jake's Resume. A test fails if any listed macro is undefined.
2. The header block comes first, then sections in this order: Education, Experience, Projects, Technical Skills, then Awards, Certifications, and Publications.
3. The template uses only packages included in the Renderer image (T07). Jake's Resume needs `latexsym`, `fullpage`, `titlesec`, `marvosym`, `color`, `verbatim`, `enumitem`, `hyperref`, `fancyhdr`, `babel` (English), `tabularx`, and `glyphtounicode.tex`.
4. A sample bank renders to a PDF with no LaTeX errors.
5. **Done first:** the Renderer's container image (TeX with only the packages the template needs) compiles the clean EB-T08 sample inside the Lambda runtime, with only `/tmp` writable (`TEXMFVAR`, `TEXMFCACHE`, and the output directory under `/tmp`). The image size, the compile time, and the cold-start time are written in `architecture.md`. If any of them is a problem, a `Proposed` decision is recorded before more delivery work is built. If the group accepts SYS-Q06, a throwaway version of this test runs before Phase 2 and its results are recorded early.
Status: Done (2026-12-07: the `Renderer TeX tests (in the renderer image)` CI job, which fails if any test is skipped, passed on `main` at commit cfb2946, run 47725821453). Earlier notes: In Progress (2026-12-05). Merged to `main` in PR #21. All five criteria are built. Criteria 1 to 3 are tested in `services/renderer/test_template.py`, and `ci.yml` runs those on `main` (they passed at commit d96a929). Criteria 4 and 5 were checked by hand in Docker: `services/renderer/Dockerfile` and the harness `services/renderer/measure.py`. The measurements are in `architecture.md` (DEL-T01 measurements). Criterion 4's test (`test_compile.py`, `test_4_the_template_renders_a_sample_bank`) needs TeX, so CI skips it, and criterion 5 has no automated check. It's Done once CI runs them in the Renderer image (DEL-T07's image build, or OPS-T06). Criterion 5's Lambda runtime constraints now have unit tests in `services/renderer/test_compile.py` (they need no TeX, except the last): `test_t01_5_the_image_puts_every_tex_write_directory_under_tmp` (the Dockerfile sets `TEXMFVAR`, `TEXMFCACHE`, `TEXMFCONFIG`, and `TEXMFHOME` under `/tmp`), `test_t01_5_pdflatex_sees_home_and_the_tex_write_directories_under_tmp`, `test_t01_5_the_work_directory_is_created_under_tmp_by_default`, `test_t01_5_pdflatex_runs_inside_the_work_directory_it_made`, and the TeX-gated `test_t01_5_a_compile_works_with_every_tex_write_directory_empty_and_elsewhere`. The image size, compile time, and cold-start time are measured by hand (`architecture.md`, "DEL-T01 measurements"), not by a test.

### DEL-T02: Sanitize source and compile safely
Depends on: DEL-002, DEL-023, EB-009, EB-012, EB-023, EB-T01
Acceptance criteria:
1. Every item's `source` is checked against the macros the template defines plus the commands `allowed_commands()` returns (DEL-023). Any other macro is reduced to its text arguments. A test checks that the words stay the same, and that the EB-T08 header keeps `\underline`, `\Huge`, `\scshape`, and its links.
2. Compilation runs `pdflatex` with `-no-shell-escape`, `openin_any` and `openout_any` set to paranoid, inside a temporary directory, under a time limit (default: 20 seconds).
3. A test file that tries `\write18`, `\input`, or reading `/etc/passwd` produces no side effect, and the render fails cleanly.
4. The page count is read from the PDF that was produced.
Status: Done (2026-12-07: the `Renderer TeX tests (in the renderer image)` CI job, which fails if any test is skipped, passed on `main` at commit cfb2946, run 47725821453). Earlier notes: In Progress (2026-12-05). Merged to `main` in PR #22. All four criteria are built in `services/renderer/sanitize.py` and `services/renderer/compile.py`. Tested in `test_sanitize.py` and `test_compile.py`; the TeX tests ran and passed inside the Renderer image. `ci.yml` runs the rest on `main` (they passed at commit 6e8462c), but CI has no TeX, so it skips the tests for the time limit and work directory (criterion 2), `\write18` and writing outside the work directory (criterion 3), and the page count (criterion 4). TeX Live 2026 ignores `openin_any`, so criterion 2's read protection comes from DEL-024's document check (Accepted 2026-12-03). It's Done once CI runs the TeX tests in the Renderer image (DEL-T07's image build, or OPS-T06). Criterion 2's command line is also tested without TeX: `test_2_pdflatex_is_run_with_no_shell_escape_and_paranoid_file_access` (`test_compile.py`) stubs `subprocess.run` and checks that `pdflatex` gets `-no-shell-escape` (and neither `-shell-escape` nor `-shell-restricted`), that `openin_any` and `openout_any` are `p` and `shell_escape` is `f` in its environment, the time limit, and a work directory under the temporary parent.

### DEL-T03: Fit the resume to one page
Depends on: DEL-T01, DEL-T02, DEL-005, DEL-013, DEL-015, DEL-016, JDM-I03
Acceptance criteria:
1. **Required items** are always included: the header, all education entries, and the top-ranked role with its top bullet.
2. **Candidate pool:** every other bullet, skill-category line, and possible-section entry (Awards, Certifications, Publications) is a candidate. Possible sections are considered only once Projects and Technical Skills have nothing left that fits. Leadership and unlisted sections are never included.
3. **Effective score:** score × `decay^n`, where `n` is the number of bullets already taken from that entry. `decay` is a setting (default: 0.85), and there's no cap on bullets per entry.
4. **Fill:** the line estimate (header, section headings, role headings, and wrapped bullet lines) adds the highest-scoring candidate that fits until the page is full.
5. **Render and prune:** after rendering, if the PDF runs over one page, the lowest-scoring item that isn't required is removed and it renders again, up to 5 attempts. A role or project left with no bullets is removed too.
6. **Calibration:** the constants are tuned against the sample banks, and a test checks that every sample produces exactly one page.
7. A metric records the render attempts for each resume.
Status: Done (2026-12-07: the `Renderer TeX tests (in the renderer image)` CI job, which fails if any test is skipped, passed on `main` at commit cfb2946, run 47725821453). Earlier notes: In Progress (2026-12-05). Merged to `main` in PR #23, and `ci.yml` runs `services/renderer/test_fit.py` on `main` (it passed at commit f50ad1c). All seven criteria are built in `services/renderer/fit.py` and tested in `services/renderer/test_fit.py`. Calibration (criterion 6) ran in the Renderer image. The long sample's first render overflows at 58 lines and fits at 56, so `FIT_LINE_BUDGET` defaults to 56 (characters per line: 95). Every sample bank then fits one page on the first render. `calibrate.py` reruns the sweep. The calibration and compile tests need TeX, so CI skips them. Settings: `FIT_DECAY`, `FIT_LINE_BUDGET`, `FIT_CHARS_PER_LINE`, `FIT_MAX_ATTEMPTS`. Bullets with no role or project can't be ranked yet (DEL-Q17). It's Done once CI runs criterion 6's calibration test in the Renderer image (DEL-T07's image build, or OPS-T06).

### DEL-T08: Render bullets that have no role or project (DEL-Q17)
Depends on: DEL-T03, DEL-Q17 (answered: Luke Campbell accepted `rankedSectionBullets` in JDM-I03 on 2026-12-06), JDM-T06 (the Matcher emits the field, PR #50)
Acceptance criteria:
1. When a JDM-I03 payload carries `rankedSectionBullets: [{bulletId, score}]`, each listed bullet is a fit candidate with no entry heading. It's placed under its own section's heading, scored with DEL-T03's effective score, and its `decay^n` counts bullets already taken from that section.
2. A payload without `rankedSectionBullets` is selected and rendered exactly as before. DEL-T03's existing tests pass unchanged.
3. The Renderer handler accepts the optional field and checks its bullet IDs against the bank, like the other ranked IDs. An unknown ID is rejected the same way.
4. The EB-T08 `other_template` sample, ranked with `rankedSectionBullets`, renders to exactly one page and includes its section bullets (a TeX test in the renderer image). This is the follow-up DEL-Q17 names.
5. Every sample still renders to exactly one page (DEL-T03 criterion 6).
Accepted by: Ryan Fusco (2026-12-07, delivery owner).
Status: Done (2026-12-07: merged to `main` in PR #108; CI passed on `main` at 838250a, run 47951904618, including the `Renderer TeX tests (in the renderer image)` job). Earlier notes: In Progress (2026-12-07). Branch `DEL-T08-section-bullets`: the Renderer reads `rankedSectionBullets` in `services/renderer/fit.py` and `handler.py`. The TeX tests (criteria 4 and 5) run in CI's "Renderer TeX tests".

## Renderer and Notifier

### DEL-T04: The Renderer Lambda
Depends on: DEL-T03, DEL-003, DEL-009, DEL-010, DEL-017, DEL-021, DEL-I01, JDM-I03, EB-I03, EB-T01, DB-I03
Acceptance criteria:
1. It accepts JDM-I03 messages with `schemaVersion` 1. An unknown version fails visibly and goes to the DLQ.
2. A repeated `(sub, postingKey, docId, requestId)` is acknowledged and dropped. A `generation` lower than the match's current one is dropped.
3. If `docId` isn't the current upload, or `get_items` reports missing IDs, it sets `renderStatus=skipped` with reason `bank_replaced`, sends no email, and doesn't retry.
4. The PDF is written to `resume/{sub}/{postingKey}/g{generation}.pdf` and never overwrites another file.
5. It updates `renderStatus`, `pdfKey`, and `requestId` with writes conditional on `generation`. It never changes `generation`; whoever admits the render request sets it (DB-I04 amendment A).
6. Instant or digest is decided by the match's own `deliveryMode` (DB-I04, DB-I05), never the student's current settings. For an instant-mode `new_match`, after the delivery state is written, it invokes the Notifier asynchronously with `{schemaVersion: 1, mode: "instant", sub, postingKey, generation}` (DEL-021). A failed invoke is logged and doesn't fail the render. A `regenerate` request never invokes the Notifier.
7. Logs carry `sub`, `postingKey`, and `generation`, and never contain resume text.
Status: Done (2026-12-05). Merged to `main` in PR #24. Its unit tests pass in CI: `ci.yml` ran them on `main` at commit 28f5a06. All seven criteria are built in `services/renderer/handler.py` and tested in `services/renderer/test_handler.py`, with rendering faked. One end-to-end test renders a real one-page PDF inside the Renderer image. The image's entry point is now `handler.lambda_handler`. Settings: `TABLE_NAME`, `RESUMES_BUCKET`, `NOTIFIER_FUNCTION_NAME`, plus DEL-T02 and DEL-T03's. A render that can't compile or fit is marked `failed` and isn't retried; a missing match is retried. CI skips only the end-to-end test, which needs TeX. Wiring the queue, the role, and the image is DEL-T07. DEL-I01 fixture published in `services/renderer/contracts` (PR #111).
Revised 2026-12-03 for Luke Campbell's PR #24 review: the PDF is written with S3's conditional create (`IfNoneMatch="*"`) instead of a check then a write, so two deliveries of one generation can't overwrite each other. A refused write (`PreconditionFailed`) is a duplicate and still finishes the delivery state; `ConditionalRequestConflict` (another write still in progress) is raised, so SQS retries.

### DEL-T05: Instant emails, sent at most once
Depends on: DEL-T04, DEL-004, DEL-018, DEL-021, DEL-022, DB-I03, DB-I05, OPS-008
Acceptance criteria:
1. One email per instant match, with the PDF attached (raw MIME) and the posting details in the body. The address comes from the Profile item (DB-I05). The sender is the single verified address in the `SES_SENDER_ADDRESS` setting.
6. The email has a plain-text part and a minimal HTML part with the same content: the posting's title, company, and location, its apply link, and a note that the tailored resume is attached. Nothing else from the bank or the posting description is included.
2. `notifyStatus` moves `pending` → `sending` with a conditional write before sending. If that write fails, nothing is sent.
3. After SES accepts the message, `notifyStatus` moves to `sent`. An instant match left in `sending` by a crash stays there and is never resent (DEL-022).
4. A recipient that isn't verified in the SES sandbox ends as `failed`, with the SES reason recorded.
5. The Notifier sends only when the match is `rendered`, its `generation` equals the invoke's, and `notifyStatus` is `pending`. A repeated invoke sends nothing (DEL-021).
Status: Done (2026-12-05). Merged to `main` through PR #24: PR #25 merged into the DEL-T04 branch (commit 18abbff) just before PR #24 merged it to `main`. Its unit tests pass in CI: `ci.yml` ran them on `main` at commit 28f5a06. All six criteria are built in `services/notifier/handler.py` and `services/notifier/email_content.py`, and tested in `services/notifier/test_instant.py` with moto SES. The PDF and the Profile address are read before the email is claimed, so a failure there is retried; after the claim, a crash leaves `sending` (DEL-022). Rejections are recorded in `notifyReason` and the email reads the snapshot's scraper field names, both as DEL-025 says (Accepted 2026-12-03). Settings: `TABLE_NAME`, `RESUMES_BUCKET`, `SES_SENDER_ADDRESS`. Digest events are handled by DEL-T06.
Revised 2026-12-03 for Luke Campbell's PR #25 review: the Notifier's SES client makes one attempt per send (`total_max_attempts=1`, `ses_client()` in `handler.py`). The `sending` claim stops a second run, but the SDK's own retries happened inside one run, so an email SES accepted whose response was lost could be sent twice. The digest (DEL-T06) uses the same client.

### DEL-T06: Digest schedules and digest emails
Depends on: DEL-T05, DEL-011, DEL-019, DEL-020, DEL-026, DEL-027, DB-I01, DB-I03
Acceptance criteria:
1. Two EventBridge schedules trigger the Notifier: hourly at minute 0 (UTC), and daily at 13:00 UTC.
2. Each run reads the GSI2 bucket for this send, `DIGEST#hourly#{UTC-hour}` or `DIGEST#daily#{UTC-date}`, plus the earlier buckets it may have missed (the last 24 hourly or the last 7 daily).
3. **Rendered matches** go into one email per student, from the `SES_SENDER_ADDRESS` sender, with a plain-text part and a minimal HTML part listing each match's title, company, location, apply link, and a CloudFront signed link to its resume (7-day expiry). Each one is moved through `sending` → `sent`, as in T05, and its GSI2 fields are removed.
4. **Pending matches** are moved to the next send's bucket.
5. **Skipped and failed matches** lose the mark, and no email is sent.
6. A run repeated for the same send sends nothing twice.
7. A marked match found in `sending` for more than 15 minutes is marked `failed`, loses its mark, and isn't sent (DEL-018, DEL-022).
Status: Done (2026-12-06). Merged to `main` in PR #26, and `ci.yml` runs its unit tests on `main` (they passed at commit 8b1a899). All seven criteria are built in `services/notifier/digest.py`, `signing.py`, and `email_content.py`, and tested in `services/notifier/test_digest.py` (signed links are verified against the test key). Criterion 1's two schedules are defined in `infra/modules/resumes/digest_schedules.json`; DEL-T07 provisions them. Each run serves the window of the schedule's `scheduledTime`. Settings and the link format are in DEL-026 (Accepted). The merged code uses the `DigestSend` item of DEL-027, which is Accepted (2026-12-06), so the task is Done.
Revised 2026-12-03 for Luke Campbell's PR #26 review (confirmed by Ryan Fusco, 2026-12-06, against `services/notifier/digest.py`): a run claims all of one student's matches for an email in one DynamoDB transaction (all or none) instead of one at a time, so two overlapping runs of a window can't each email part of a student's digest. The loser claims nothing and sends nothing for that student. A match the winner didn't see stays `pending` for the next run. A transaction holds at most 100 items, so one email lists at most 100 matches, oldest first, and the rest wait for the next send. No new item type was needed. The digest also uses the single-attempt SES client from DEL-T05.
Revised again 2026-12-03 for Luke Campbell's second PR #26 review: the same transaction also creates the student's `DigestSend` item for the mode and window (DEL-027, Accepted 2026-12-06), so two runs that select different matches still send one email per student per window. A run that loses leaves its matches `pending` for the next send, and one email lists at most 99 matches. The Notifier's role needs `dynamodb:PutItem` (DEL-T07).

## Infrastructure

### DEL-T07: Provision the Renderer, the Notifier, and the schedules
Depends on: DEL-T04, DEL-T06, OPS-004, OPS-I01, OPS-I03, OPS-I04, OPS-T04, OPS-T05, OPS-T07
Acceptance criteria:
1. The `renderer` image holds a minimal TeX distribution with only the packages the template uses (DEL-T01). The Notifier has its own small image.
2. Both functions, the render queue's consumer settings, and the two schedules are in the `resumes` Terraform module (SYS-Q03).
3. **Renderer role:** read the bank through the package, write `resume/`, update match delivery fields, and invoke the Notifier (DEL-021).
4. **Notifier role:** query GSI2, read the Profile item (the email address, DB-I05), read `resume/` objects (to attach the PDF to instant emails, DEL-004), update delivery fields, read the signing key, and send through SES.
5. Alarms cover render-queue DLQ depth, Renderer errors, and SES bounces.
Status: Done (2026-12-07). Live smoke on dev, 2026-12-07 night (tracker AWS-38, AWS-41, AWS-42; commits 75330dd and d096438): the Renderer, the Notifier, the render queue and the two schedules (disabled) are applied on dev by Deploy run 47964049293 (AWS-33). A contract-fixture render request produced a one-page PDF in about 12 seconds, its signed link returned the PDF, and a daily digest sent exactly one email, with a repeat run sending none. The instant-email path is covered by unit tests only, because it needs a new discovery; Bedrock has no quota on the account (AWS-40). Earlier notes: Merged to `main` in PR #40 (PR #27 had merged it only into the DEL-T06 branch). Delivery's part of the module is built in `infra/modules/resumes/delivery.tf`, with 7 plan and mock-apply checks in `tests/delivery.tftest.hcl` (`terraform test`, no AWS). The Notifier's image is `services/notifier/Dockerfile` (built and import-checked by hand: 782 MB, nearly all the Lambda base). Everything other areas own comes in as variables: the table, the resumes bucket, the signing-key secret and key pair ID (OPS-T04, OPS-T05), the alarm topic (OPS-T07), and the render queue and its DLQ (JDM-T10). The Renderer's timeout is 160 s (5 attempts of 20 s, plus 60), so the render queue's visibility timeout must be at least 960 s. The schedules start disabled (`schedules_enabled`). `infra/envs/dev` now calls the `resumes` module (OPS-T03, PR #59), switched on only once the render queue exists (`local.resumes_enabled`), and `ci.yml`'s Terraform job runs `tests/delivery.tftest.hcl` (it passed on `main` at commit a8dd9ce, 2026-12-07). Not done yet: the render queue (JDM-T10, Luke Campbell; handoff agreed in OPS-Q14) and the first apply. It's Done when it deploys to dev. Fix 2026-12-09 (branch `DEL-T07-digest-scheduled-time`, Ryan Fusco's agent): every scheduled digest run since the schedules were enabled (AWS-36) failed with `ValueError` because `jsonencode` wrote the schedule input's `<aws.scheduler.scheduled-time>` as `<...>`, which Scheduler does not substitute; the input now keeps `<` and `>` literal, and `tests/delivery.tftest.hcl` checks the raw string.
Revised 2026-12-03 for Luke Campbell's PR #27 review: the `resumes` module takes `render_queue_visibility_timeout_seconds`, and a precondition on the Renderer's event source mapping refuses a plan unless it is at least 6 times the Renderer's timeout (160 s with the defaults, so 960 s). The queue is JDM-T10's (Luke Campbell), so when the environment calls both modules it passes the ingestion module's render queue visibility timeout here. That needs JDM-T10 to output it; I'm asking Luke for this on PR #27.
