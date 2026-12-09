# Job Discovery and Matching Test Plan

Owner: Luke Campbell. Phase 3 draft, 2026-12-07, written by Ryan Fusco's agent. Approved by: Luke Campbell (2026-12-08, reported by Ryan Fusco), as owner of this area.
Covers `job-discovery-and-matching/implementation-plan.md` (JDM-T01 to JDM-T13) and JDM-I01 to JDM-I05. Layers and statuses are in `AGENTS.md` in this folder.

Unit tests live in `services/scraper/`, `services/matcher/`, and `libs/froop_budget/`. Jobicy HTTP is always faked.

## Task cases

### JDM-TC-01: Greenhouse adapter
Covers: JDM-T01 (criteria 1 to 4)
Type: unit
Preconditions: none
Steps: run the Greenhouse adapter tests in `services/scraper/`
Expected: the criteria's tests pass.
Status: Pass

### JDM-TC-02: Jobicy adapter and local harness
Covers: JDM-T11 (criteria 1 to 6)
Type: unit
Preconditions: faked Jobicy HTTP
Steps: run `test_jobicy.py`, `test_description_text.py`
Expected: postings are normalized and attributed; the harness runs offline.
Status: Pass

### JDM-TC-03: DynamoDB discovery worker
Covers: JDM-T12
Type: unit
Preconditions: moto
Steps: run `test_dynamo_discovery.py`, `test_reconcile_pending.py`
Expected: postings are stored once per key; retries are safe.
Status: Pass

### JDM-TC-04: Persist, dispatch and recover Jobicy subscriber work
Covers: JDM-T02 (criteria 1 to 5)
Type: unit
Preconditions: moto
Steps: run `test_discovery_fanout.py`, `test_match_dispatch.py`, `test_enrollment_backfill.py`
Expected: work items are durable; recovery re-queues stuck work. Task is In Progress; the live recovery criteria are `SYS-TC-04`.
Status: Not Run

### JDM-TC-05: Sources, subscriptions and manual refresh
Covers: JDM-T03 (criteria 1 to 4, as amended for the fixed feed; Accepted 2026-12-08)
Type: unit
Preconditions: the one catalog feed `jobicy.engineering` (JDM-I01 amendment A); moto table from `froop_keys.testing`
Steps: `services/scraper/test_dynamo_discovery.py::test_jdm_t03_criterion_1_*`; `services/matcher/test_sources_subscriptions.py` (criteria 2 and 4); JDM-T02's dispatch tests for criterion 3's persistence-before-enqueue half
Expected: the Source is seeded once and never overwritten; shared items name no student; a new subscriber gets existing eligible jobs; unsubscribing stops new work and keeps old matches. The refresh cooldown has no route to test under the fixed feed.
Status: Not Run

### JDM-TC-06: Dispatcher and board reconciliation
Covers: JDM-T04 (criteria 1 to 5)
Type: unit
Preconditions: task is Blocked (JDM-003 Proposed)
Steps: none until unblocked
Expected: to be written when the task is `Planned`.
Status: Not Run

### JDM-TC-07: Shared cost reservation package
Covers: JDM-T05 (criteria 1 to 5), JDM-I04
Type: unit
Preconditions: moto
Steps: run `libs/froop_budget/test_budget.py`: hourly user and platform caps, the daily cap, release on failure, concurrent reservations
Expected: a reservation over a cap is refused; caps come from configuration.
Status: Not Run

### JDM-TC-08: Bank-aware structured ranking
Covers: JDM-T06 (criteria 1 to 6)
Type: unit
Preconditions: Bedrock faked; CountTokens faked, including AccessDenied (fallback to the byte bound)
Steps: run `test_bank_ranking.py`, `test_ranking_lease.py`
Expected: selected bullets come from the bank, verbatim. Passed 2026-12-09 in CI (`test_bank_ranking.py`, `test_ranking_lease.py`, `test_ranking_quality.py`); live ranking on dev is `lexical_v1` (no Bedrock quota).
Status: Pass

### JDM-TC-09: Apply settings and create matches
Covers: JDM-T07 (criteria 1 to 5)
Type: unit
Preconditions: moto
Steps: run `test_match_creator.py`
Expected: a match is created once (conditional write); filters and digest indexing follow settings.
Status: Pass

### JDM-TC-10: Deliver stored render payloads safely
Covers: JDM-T08 (criteria 1 to 5), JDM-I03
Type: unit
Preconditions: moto SQS
Steps: run `test_render_handoff.py` against the Renderer's `contracts/` fixture
Expected: the render message validates; a failed send is retried safely. In Progress.
Status: Not Run

### JDM-TC-11: Regeneration commands
Covers: JDM-T09 (criteria 1 to 4), JDM-I05
Type: unit
Preconditions: JDM-T09 merged (#126)
Steps: `python scripts/run_tests.py services/matcher` runs `test_regeneration.py`: one test per criterion (`test_jdm_t09_criterion_1_*` to `_4_*`), plus the API send failure and lost acknowledgement for the same command (DB-AP16).
Expected: uploads fan out only after their own successful bank replacement, over active, unexpired, unapplied matches; per-match regeneration ranks the retained snapshot; retries make one operation with increasing generations; no new digest mark or email.
Status: Not Run

### JDM-TC-12: Infrastructure, metrics and operating instructions
Covers: JDM-T10 (criteria 1 to 5)
Type: integration
Preconditions: mocked provider
Steps: `terraform test` in `infra/modules/ingestion` and `infra/envs/dev` (`safety.tftest.hcl`, `discovery.tftest.hcl`); the Matcher image start-up check in CI
Expected: queues, DLQs, concurrency and schedule flags are as the criteria say. Live criteria Not Run.
Status: Not Run

### JDM-TC-13: Jobicy contracts reconciled
Covers: JDM-T13 (criteria 1 to 5)
Type: unit
Preconditions: none
Steps: run `test_jobicy_postings.py`, `test_enrollment_backfill.py`
Expected: stored shapes match DB-I04 amendments and JDM-I01 amendment A. In Progress.
Status: Not Run

## Interface cases

### JDM-TC-14: JDM-I01 sources, subscriptions and refresh
Covers: JDM-I01 (including amendment A)
Type: integration
Preconditions: the API's `contracts/` fixtures
Steps: the API writes a subscription; the Matcher's enrollment reads it
Expected: the item shape is accepted on both sides.
Status: Not Run

### JDM-TC-15: JDM-I02 match-work and discovery queue messages
Covers: JDM-I02
Type: integration
Preconditions: queue message fixtures
Steps: validate the producer's message and the consumer's parser; replay a duplicate
Expected: both agree; a duplicate is a no-op.
Status: Not Run

### JDM-TC-16: JDM-I03 render request message
Covers: JDM-I03
Type: integration
Preconditions: see `DEL-TC-05`
Steps: validate the Matcher's message against the Renderer's validator
Expected: valid. Cross-area: Ryan Fusco also reviews.
Status: Not Run

## New cases (gaps)

### JDM-TC-17: Live-sized postings against configured Matcher limits
Covers: JDM-T06 (criteria 1 to 6), JDM-T10
Type: unit
Preconditions: synthetic postings sized like real Jobicy descriptions (short, typical, and very long HTML); limits read from the Matcher's configuration (`MATCHER_MAX_INPUT_TOKENS`, output limit), not copied. Note: the dev defaults (8000 input, 1500 output) are being raised to 40000 and 4096 (pending, not yet applied); this case follows whichever values are configured.
Steps: run each posting through the ranking input builder with the byte-count fallback (CountTokens denied) and with a faked token count
Expected: a typical real posting is not rejected for size; a posting over the configured limit is rejected for the documented reason. Luke Campbell's 2026-12-07 live check showed most real postings rejected at 8000 with the fallback. Part of OPS-T16; live part is `SYS-TC-12`. Passed 2026-12-09 in CI (`services/matcher/test_limits_realistic.py`, OPS-T16).
Status: Pass

### JDM-TC-18: Enrollment backfill is forced to daily delivery
Covers: JDM-T07, JDM-T13, DEL-028
Type: unit
Preconditions: moto; a new subscription with existing postings
Steps: run backfill with an instant-mode student; then a new discovery
Expected: backfill matches are daily; only a new discovery can trigger an instant email. Live: `SYS-TC-08`.
Status: Not Run

### JDM-TC-19: Cost caps stop the Matcher
Covers: JDM-T05, JDM-T06, JDM-I04
Type: unit
Preconditions: caps set low
Steps: drive the Matcher until a cap refuses a reservation
Expected: remaining work is deferred, not dropped; no Bedrock call is made past the cap. Live: `SYS-TC-17`. Passed 2026-12-09 in CI (`libs/froop_budget/test_budget.py` and the deferred-budget cases in `test_bank_ranking.py`).
Status: Pass

### JDM-TC-20: Keyword ranking when Bedrock has no quota
Covers: JDM-T14 (criteria 1 to 8)
Type: unit, plus a live check
Preconditions: `MATCHER_RANKER=lexical`; the bank fixtures in `libs/experience_bank/contracts/banks/`
Steps: `services/matcher/test_lexical_ranking.py` (scores, stable order, no Bedrock or budget call, `lexical_v1` version, same JDM-I03 payload); live, AWS-40's recovery ticks on dev
Expected: a valid render payload built from the student's own items with no model call and no reservation; a match ranked `lexical_v1` rendered on dev (AWS-40, 2026-12-08: 3 matches).
Status: Pass
