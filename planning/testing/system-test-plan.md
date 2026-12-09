# System Test Plan

Phase 3 draft, 2026-12-07, written by Ryan Fusco's agent. This plan crosses areas, so it needs all three owners. Approved by: Graham Cohick (2026-12-08), Ryan Fusco (2026-12-08), Luke Campbell (2026-12-08, reported by Ryan Fusco). All three owners have approved. Ryan coordinates the live runs; build-and-operation holds the automation tasks (OPS-T14 to OPS-T19, `Proposed`).
Covers the end-to-end flows and every boundary that crosses areas. Layers, auth, clean-up and cost limits for the live cases are in `AGENTS.md` in this folder. The smoke steps map to `aws-deploy-tracker.md` section 5 (AWS-37 to AWS-43); when a live case runs, copy its date and one-line result to that row.

Rules for every live case: dev only, a throwaway Cognito user, synthetic resume and verified recipient, no resume text, emails, tokens or account IDs in the result.

## End-to-end flow (AWS-37 to AWS-43)

### SYS-TC-01: Sign in and call the API
Covers: WEB-T02, WEB-T03, WEB-T11, WEB-I02
Type: e2e
Preconditions: dev deployed; test user
Steps: hosted-UI sign-in; `GET /me` with the access token
Expected: 200 and a profile created for the user. Tracker AWS-37 is Done (2026-12-07, manual).
Status: Pass

### SYS-TC-02: Upload a `.tex`; the parser marks it parsed; the bank shows
Covers: EB-T02, EB-T03, EB-T04, EB-T07, WEB-T06, WEB-T12, EB-I01
Type: e2e
Preconditions: SYS-TC-01; synthetic sample resume (EB-T08)
Steps: `POST /uploads`; PUT the file to the link; poll `GET /experience`; open the Resume screen
Expected: upload ends `parsed`; bullets equal the source text; the parser's DLQ stays empty. Tracker AWS-38.
Status: Not Run

### SYS-TC-03: Subscribe to the Jobicy feed; discovery stores postings
Covers: JDM-T02, JDM-T11, JDM-T12, WEB-T07, JDM-I01
Type: e2e
Preconditions: SYS-TC-02; catalog seeded
Steps: `PUT` a subscription; run one discovery by hand (not the schedule)
Expected: postings stored once each; no duplicates on a second run. Tracker AWS-39.
Status: Not Run

### SYS-TC-04: Matcher bootstrap needs schedule or two recovery invokes
Covers: JDM-T02, JDM-T10, DB-I04 amendment D
Type: e2e
Preconditions: SYS-TC-03; `schedule_enabled` is false (Luke Campbell's 2026-12-07 live check)
Steps: after a new subscription, check for matches; invoke `matcher_recovery` once, check; invoke again, check
Expected: documents the real behavior: no match until the schedule is on or two recovery invokes ran. The smoke script does the two invokes. If the behavior is changed, update this case first.
Status: Not Run

### SYS-TC-05: Matcher creates a match and a render message; spend is reserved within caps
Covers: JDM-T05, JDM-T06, JDM-T07, JDM-T08, JDM-I03, JDM-I04
Type: e2e
Preconditions: SYS-TC-04; Bedrock model access
Steps: read the Match item, the render queue depth, and the budget records
Expected: one match per posting; reservations are inside the hourly and daily caps. Tracker AWS-40.
Status: Not Run

### SYS-TC-06: Renderer produces a one-page PDF; the dashboard link opens it
Covers: DEL-T04, DEL-I01, WEB-T04 (criterion 2), WEB-T08
Type: e2e
Preconditions: SYS-TC-05
Steps: wait for the PDF object; `GET /matches/{postingKey}`; fetch the signed link; count pages
Expected: one page; text equals the bank's bullets; an unsigned or expired link is refused. Tracker AWS-41.
Status: Not Run

### SYS-TC-07: Email, instant and daily digest
Covers: DEL-T05, DEL-T06, DEL-I01
Type: e2e
Preconditions: SYS-TC-06; SES sandbox, recipient verified
Steps: instant mode: one new discovery; digest mode: invoke the digest once
Expected: exactly one instant email and one digest with a signed link, shown by the delivery state and the send counts; a repeat invoke sends nothing. A person opens the real email once. Tracker AWS-42.
Status: Not Run

### SYS-TC-08: Enrollment backfill matches go to daily delivery
Covers: JDM-T07, JDM-T13, DEL-028, DEL-T05
Type: e2e
Preconditions: SYS-TC-03; student in instant mode
Steps: subscribe after postings exist; then add one new posting
Expected: backfill matches are daily and send no instant email; only the new posting sends an instant email. Offline twin: `JDM-TC-18`.
Status: Not Run

### SYS-TC-09: Regeneration makes a new PDF without email
Covers: WEB-T10, JDM-T09, JDM-I05
Type: e2e
Preconditions: SYS-TC-06; JDM-T09 deployed (#126, Done)
Steps: `POST` a regeneration request for a match
Expected: a new PDF at the next generation, with no email and the previous PDF kept.
Status: Pass

### SYS-TC-10: Delete the bank; the data is gone
Covers: WEB-T06, WEB-012, DB-T01, EB-T01
Type: e2e
Preconditions: SYS-TC-02
Steps: `DELETE /experience`; list the upload, bank and derived items under the user's `sub`; then delete the Cognito user
Expected: nothing left but items with a TTL; the PDFs follow the documented rule. Tracker AWS-43 (first half).
Status: Not Run

### SYS-TC-11: Dead-letter queue backlog alarms, then redrive once
Covers: OPS-T08, OPS-T10, JDM-I02, OPS-TC-13
Type: e2e
Preconditions: dev deployed; a bad message in the parser DLQ (sent by the run)
Steps: wait for the alarm; fix the cause; start a redrive (`RUNBOOK.md` section 11); watch the move task
Expected: the alarm fires; the queue empties without a duplicate effect. Tracker AWS-43 (second half).
Status: Not Run

## Realistic data and limits

### SYS-TC-12: Live-sized Jobicy postings against deployed Matcher limits
Covers: JDM-T06, JDM-T10, OPS-I05 amendment A
Type: e2e
Preconditions: a handful of real-sized postings (fetched through the fake-free adapter once, stored as synthetic fixtures with no real company text kept in git)
Steps: read the Matcher's deployed limits (`MATCHER_MAX_INPUT_TOKENS` and the output limit) from its configuration; run the postings; count rejections by reason
Expected: the case reads the deployed values and does not hard-code them. Note: dev's 8000/1500 were raised to 48000/4096 by PR #119 (deployed 2026-12-07); with 8000 plus the byte-count fallback most real postings are rejected, which this case must catch. After the raise, typical postings pass. Offline twin: `JDM-TC-17`. Run read-only on dev 2026-12-08 through `scripts/limits_live.py` (OPS-T16, which OPS-T14's smoke run calls): 0 of 362 stored postings over the 48000 input bound, no recorded size rejections; stays Not Run until JDM-T06 (its other covered task) is Done.
Status: Not Run

### SYS-TC-13: Real-sized resume through the parser on dev
Covers: EB-T03, EB-T04, EB-T06, WEB-T06
Type: e2e
Preconditions: synthetic 1, 2 and 3 page resumes
Steps: upload each; read the result and the Bedrock reservations
Expected: parsed or refused with the documented reason; never truncated. Offline twin: `EB-TC-12`.
Status: Not Run

## Security and privacy

### SYS-TC-14: Logs hold no resume text, emails, tokens or job descriptions
Covers: OPS-I04, WEB-005, EB-T07, DEL-T05, JDM-T07
Type: e2e
Preconditions: a finished smoke run with canary text in the synthetic resume and a canary posting phrase
Steps: search each Lambda's CloudWatch log group for the run's window for the canaries, the test user's address, and `eyJ` token prefixes
Expected: zero hits. Offline twins: `EB-TC-14`, `DEL-TC-11`, `WEB-TC-14`. Task: OPS-T17. Tool: `python scripts/log_privacy_scan.py --start <run start> --end <run end>` (counts and log group names only). A 24-hour scan of dev on 2026-12-08 (no smoke run in it) found 0 hits in 6 log groups.
Status: Not Run

### SYS-TC-15: Uploaded LaTeX is never run
Covers: EB-009, DEL-002, EB-T03, DEL-T02
Type: e2e
Preconditions: hostile synthetic `.tex` (see `EB-TC-13`)
Steps: upload it on dev; check the parser result and that no Renderer run was triggered by it
Expected: parsed as text or refused; no file read, no process, no network.
Status: Not Run

### SYS-TC-16: Per-student isolation on dev
Covers: WEB-005, WEB-I02, WEB-T08
Type: e2e
Preconditions: two test users
Steps: user B requests user A's match, bank, upload link, and a signed link copied from A
Expected: none work except A's own signed link until it expires. Offline twin: `WEB-TC-13`.
Status: Not Run

### SYS-TC-17: Cost caps and the smoke run's own budget
Covers: OPS-002, OPS-010, JDM-I04, OPS-T09
Type: e2e
Preconditions: caps known
Steps: read hourly and daily reservations before and after a run; read the budget alert state
Expected: the run adds only a few cents and stays under every cap; the run refuses to start when headroom is low. Offline twin: `JDM-TC-19`.
Status: Not Run

## Cross-area contracts and deploy health

### SYS-TC-18: Contract fixtures match their consumers, and dev matches `main`
Covers: EB-I01, JDM-I02, JDM-I03, DEL-I01, WEB-I01, DB-I04, OPS-I01
Type: integration
Preconditions: each providing folder's `contracts/`
Steps: every consumer's test validates the provider's sample payloads; after a deploy, the read-only plan shows no change and the served dashboard reports the deployed commit
Expected: no consumer has a private copy of a provider's shape; dev equals `main`. Audit which boundaries lack a fixture (new cases per gap).
Status: Not Run

### SYS-TC-19: Duplicate and retried messages are safe end to end
Covers: EB-T07, JDM-T07, JDM-T08, DEL-T04, DEL-T05
Type: integration
Preconditions: offline fakes for the chain Matcher, render queue, Renderer, Notifier
Steps: deliver each message twice, and drop the second stage once
Expected: one match, one PDF, one email; the retry completes the chain.
Status: Not Run

### SYS-TC-20: Browser smoke of the dashboard on dev
Covers: WEB-T11 to WEB-T15, WEB-TC-15
Type: e2e
Preconditions: SYS-TC-01; OPS-T19
Steps: headless browser signs in, visits every screen, opens a PDF link
Expected: no console errors. After the demo. Passed 2026-12-09 on dev through OPS-T19 (`scripts/dashboard_smoke.py`).
Status: Pass

## Coverage gaps to carry to Phase 3 review

- Per-criterion mapping: each plan covers tasks by criteria range; OPS-T18 checks it by script.
- JDM-T03 is Done (2026-12-08; criteria amended for the fixed feed, accepted by Luke Campbell). JDM-T09 is Done; its live case SYS-TC-09 passed in OPS-T14's smoke run (2026-12-08). JDM-T04 is Superseded (JDM-013), so it has no cases.
- No test yet for a Matcher that never leaves "waiting for recovery" (SYS-TC-04) other than the manual note.
