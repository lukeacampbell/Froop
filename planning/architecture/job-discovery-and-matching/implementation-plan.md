> **Phase 2, deployed Jobicy feed.** JDM-T02 and JDM-T10 describe Jobicy work and deployment. Greenhouse board criteria in legacy tasks apply only to local tools.

# Job Discovery and Matching Implementation Plan

Owner: Luke Campbell. Contributor: Ryan Fusco (Matcher/ranking).

### JDM-T01: Implement the Greenhouse adapter
Depends on: JDM-001; approved Phase 2 transition
Acceptance criteria:
1. Fetches the fixed public Job Board endpoint with descriptions, without credentials, Chromium, Playwright, or other providers.
2. Validates token/recognized board URL; arbitrary hosts, credentials, ports, malformed tokens and redirects off the fixed API host cannot trigger a fetch.
3. Parses post ID, title, location, URL and description; missing required fields or malformed/partial/oversized responses fail the poll without changing availability. HTML is converted to safe plain text, never executed.
4. A configured 10-second HTTP timeout, 5 MiB response limit and at most three attempts bound work. 429/5xx/timeouts use bounded backoff and honor Retry-After within remaining execution time; persistent errors are visible. These are application defaults, not provider rate-limit claims.
Status: Done (2026-11-23; scoped Phase 2 approval from Luke)

Implementation: `services/scraper/greenhouse.py`, runnable directly or through
`GreenhouseClient.fetch`. Standard-library HTTP and HTML parsing avoid new
dependencies. Reject all redirects; validate the entire response and total before
returning jobs. No database or availability writes are performed. Defaults are
10 seconds per request, 5 MiB, three attempts, and a 35-second polling budget.
Socket timeouts do not bound OS DNS resolution; deployment must also impose a
hard Lambda timeout. These choices implement the existing JDM-T01 criteria.

Validation: 15 offline unit tests passed on Python 3.12.10. A live unauthenticated
poll of the public `greenhouse` board returned 26 validated jobs on 2026-11-23.
Provider reference: https://docs.greenhouse.io/job-board.html. Usage and design
reasoning are in `services/scraper/README.md`. No infrastructure was deployed.

**User-authorized local batch extension (2026-11-23):** Luke requested a resumable
checker for the imported company catalog. `services/scraper/check_catalog.py`
reuses the adapter with three workers, spaced starts, default unverified-only
selection, durable per-result progress and periodic catalog snapshots. Explicit
failed/all modes support rechecks. This extends local verification only, not
JDM-T02 persistence or JDM-T04 scheduled AWS discovery. Ten batch unit tests cover
resume, interruption, corruption, selection and locking (25 tests total).

### JDM-T02: Persist, dispatch and recover Jobicy subscriber work
Depends on: JDM-004 (Jobicy revision), JDM-I02, DB-I04 including Jobicy amendments B and C and regeneration amendment A.
Acceptance criteria:
1. Use canonical jobicy.{jobPostId} keys. Only advertised, unexpired Jobicy postings are eligible. Feed absence does not deactivate a posting.
2. Before acknowledging PendingDiscovery, page through subscribers and transactionally persist one new-match Work per eligible user/posting. Check membership and filters at write time. An expired posting emits the OPS-I04 structured posting_expired terminal event before guarded acknowledgement; CloudWatch counts are operational and may repeat on retry.
3. Dispatch only committed work. Recover uncertain sends with the same reference. Conditional leases and fencing prevent stale writers. Operator redrive preserves identity.
4. Recover due deferred_budget work after its reset, waiting_bank when a bank is current, and abandoned ranking after lease expiry. Bound pages and attempts, and retain replayable state after interruption. Recovery must work with the deployed Jobicy schedule under JDM-014.
5. JDM-T07 owns atomic match creation and immutable snapshots, including the 128 KiB snapshot and 300 KiB item bounds. JDM-T02 replay must preserve progress for existing work.
Scope of #46 to #48: fan-out, unsent pending dispatch and fenced claims. Criterion 4 remains open after those slices. The deployed worker reads its page budget from environment configuration, uses the Lambda region and clears matchQueueSentAt on return to pending.
Status: Done (2026-12-08). Criteria 1 to 5 are covered by the Matcher unit tests in CI (#46 to #48, #52, #72, #118). Live on dev under the hourly schedule (AWS-36): `froop-dev-matcher-recovery-hourly` ran at :47 every hour from 17:47 to 21:47 UTC, each run `complete` (5 or 6 pages); after the 18:17 scheduled discovery stored 89 new postings, the 18:47 run acknowledged every PendingDiscovery (none left) and created no Work, which is correct: none of the 89 titles passes the one subscriber's title filter, and the other student has no Settings (JDM-009). Checked read-only by Ryan Fusco's agent for Luke Campbell. Previously: In Progress. The Matcher recovery page handles the four new-match states in criterion 4. JDM-T10 still needs to wire the hourly worker, time budget, and durable checkpoint under OPS-I05. 2026-12-08 live note: two manual `matcher_recovery` invokes on dev (5 pages, complete) recovered and dispatched a subscribed student's work (AWS-39, AWS-40). The hourly schedule is still off pending AWS-36. *Resolved 2026-12-08: the hourly schedules are on (AWS-36 Done, deploy run 48116310852).*

New-discovery fan-out is implemented in `services/matcher/discovery_fanout.py`. Call
`fanout_pending_page(client, table, posting_key)` per pending posting and continue
on `more`. The pending record stores the completed subscriber page cursor. The
worker creates deterministic `new:{postingKey}` work under each eligible user and
acknowledges the posting after the final page. The subscriber GSI is eventually
consistent. First-subscription backfill covers enrollment and remains separate.
With a match queue URL, fan-out sends the JDM-I02 reference after work admission.
The sender records matchQueueSentAt only after SQS accepts the message. The
standalone match_dispatch.py recovery pass pages through unsent pending work, due budget
resets, expired ranking leases, and waits with a current bank (EB-I03). It orders eligible
work within a page by due time, preserves saved rankings and attempt counts, and returns
the scan cursor only after all sends on that page succeed. An uncertain send can produce
duplicate references to the same work. The ranking_lease.py consumer accepts a JDM-I02 reference, rechecks membership and
conditionally takes an expiring lease. Each takeover increments leaseGeneration
and attemptCount. Ranking result transactions must update the Work row using
RankingLease.write_guard and commit their other writes in the same transaction.
The batch adapter leaves contested leases and uncommitted outcomes retryable.
Ranking, delivery, scheduled recovery, IAM, and live deployment are later steps.

### JDM-T03: Integrate sources, subscriptions and manual refresh
Depends on: JDM-T02, JDM-013, JDM-I01, JDM-009, WEB-T07, JDM-Q01
Acceptance criteria:
1. Seed operation is idempotent for catalog boards; API owns user-added source and subscription writes under the agreed schema.
2. Two users cannot read/modify each other's private source records; public posting reuse reveals no private source membership.
3. Refresh cooldown is atomic across concurrent requests; persistence precedes enqueue; failed enqueue still results in later dispatch.
4. Subscribe to an existing board produces eligible existing jobs on its next successful poll. Unsubscribe/deletion prevents new work but retains historical matches.

**Amendment to the criteria (Accepted 2026-12-08; drafted by Ryan Fusco's agent for Luke Campbell). Accepted by: Luke Campbell (2026-12-08, reported by Ryan Fusco).** The criteria predate JDM-013 and JDM-I01 amendment A, which make deployed discovery one fixed catalog feed (`jobicy.engineering`) with no private sources, no source create/delete and no manual-refresh route. Read them for the fixed feed as:
1. The worker seeds the one catalog Source idempotently, without overwriting its config or health; the API owns subscription writes (WEB-T07). *User-added sources no longer exist.*
2. Shared postings, the Source and its checkpoints name no student; each student's work stays in that student's partition, and one student can't change another's subscription. *Private source records no longer exist.*
3. **Not applicable under the fixed feed:** there is no refresh route, so there is no cooldown to make atomic (JDM-I01 amendment A; the API returns 404 for it). Its other half, "persistence precedes enqueue; a failed enqueue is dispatched later", is already met for discovery work by JDM-T02 (`services/matcher/test_match_dispatch.py`: `test_normal_fanout_sends_only_committed_references`, `test_failed_send_leaves_work_and_page_recoverable`, `test_lost_send_response_replays_same_work_identity`).
4. A new subscriber gets the feed's existing eligible jobs (enrollment backfill, newest 25 after filters, DB-AP23) and later postings on the next scheduled pass; unsubscribing prevents new work and keeps historical matches.

Evidence per amended criterion: (1) `services/scraper/test_dynamo_discovery.py::test_jdm_t03_criterion_1_seeding_the_feed_source_is_idempotent` and `test_source_meta_preserves_config_and_tracks_health_transactionally`; the API side `services/api/tests/test_sources_subscriptions.py` (`test_subscribing_writes_the_subscription_item_and_returns_201`, `test_a_second_request_is_409_and_writes_nothing`). (2) `services/matcher/test_sources_subscriptions.py::test_jdm_t03_criterion_2_shared_postings_reveal_no_membership`; API: `test_subscribing_does_not_change_another_students_state`, `test_unsubscribing_leaves_another_students_subscription`, `test_a_sub_in_the_query_is_ignored`. (3) API: `test_source_management_routes_are_404`, `services/api/tests/test_request_handling.py::test_fixed_feed_has_no_private_board_or_refresh_routes`. (4) `test_jdm_t03_criterion_4_a_new_subscriber_gets_the_feeds_existing_eligible_jobs`, `test_jdm_t03_criterion_4_unsubscribing_stops_new_work_and_keeps_old_matches`, `test_ranking_lease.py::test_unsubscribe_during_claim_fails_closed`, `test_enrollment_backfill.py`; API: `test_it_leaves_historical_matches_alone`. Live on dev: one `Source` item, two `Subscription` items, backfill produced 3 matches (AWS-39, AWS-40), and scheduled passes run hourly (JDM-T13).
Status: Done (2026-12-08, PR #127). Luke Campbell accepted the criteria amendment above; every amended criterion's tests pass in CI on #127 (criterion 3 is not applicable under the fixed feed, with its persistence-before-enqueue half covered by JDM-T02). Previously: In Progress; before that Planned (2026-12-08; its blocker JDM-T02 is Done).

### JDM-T04: Build dispatcher and board reconciliation
Depends on: JDM-T02, JDM-T03, JDM-003/004, OPS-I05
Acceptance criteria:
1. One 15-minute tick dispatches due polls at a configurable hourly cadence; no schedule resource is created per source.
2. Paginated scans persist continuation checkpoints and finish across bounded runs without losing tail pages. Sources are conditionally leased; expired dispatch claims recover.
3. Every successful poll reconciles current subscribers against active postings, including posts seen before subscription and work missed by failed queue sends.
4. Due budget work and expired worker leases resume; terminal failures stop automatic retries and expose an operator redrive path.
5. One broken board does not stop other boards; metrics distinguish poll failure, queue failure and no new postings.
Status: Superseded (2026-12-08). JDM-013 and OPS-I05 replaced the separate dispatcher with Jobicy discovery and Matcher recovery schedules. AWS-36 verifies both on dev.

### JDM-T05: Build shared cost reservation package
Depends on: JDM-006, JDM-I04 (agreed), DB-I04, OPS-002/010
Acceptance criteria:
1. Concurrent reservations cannot exceed any configured per-user hourly, platform hourly or daily cap; all counter updates and unique reservation creation are atomic.
2. Repeating an attempt ID cannot charge twice or authorize a second model invocation. Every new invocation reserves separately, including model retries.
3. UTC hour/day boundaries and counter expiry are explicit; uncertain calls remain charged and actual usage is logged separately.
4. Denied work returns the correct latest exhausted-window reset; a call larger than an entire cap or unknown pricing returns blocked configuration.
5. Parser and Matcher use the same package contract; parser adoption is EB-T06 in `experience-bank/implementation-plan.md` (JDM-Q02).
Status: Done (2026-12-08). Every criterion is met and its tests pass in CI on `main`: criteria 1, 2 and 4 in `libs/froop_budget/test_budget.py` (#38); criterion 3's Matcher side in #124 (actual Bedrock tokens as `BedrockInputTokens`/`BedrockOutputTokens` and a `bedrock_usage` log, apart from the reservation; CI passed on `main` at 6ac69ff), the parser side in #28; criterion 5 by the parser (#28) and the Matcher (#50) using the same package. Live Bedrock spend can't be shown on dev (0 quota, JDM-017), so the live part stays with JDM-T06. Previously: In Progress (JDM-I04, DB-I04 base, OPS-I01 to I05 agreed). The shared package is implemented in `libs/froop_budget`. Its offline tests cover pricing, all three caps, duplicates, concurrent callers, UTC resets and uncertain writes. The parser uses the shared reservation package (#28). Matcher reservation integration merged in #50.

### JDM-T06: Implement bank-aware structured ranking
Depends on: JDM-T02, JDM-T05, JDM-005, EB-I03, JDM-Q02
Acceptance criteria:
1. Reads bank exclusively via EB-I03; term resolver and dictionary version are not required in v1 (JDM-008); missing bank waits durably and unclassified sections are excluded.
2. Uses one structured ranking call per attempt, after filters, with configured model/token bounds and a successful unique cost reservation.
3. Rejects invented/duplicate IDs, wrong parent relationships, nonfinite/out-of-range scores and generated resume text. Ties are stable.
4. Job content cannot alter instructions, call tools or execute markup; stored bank text stays unchanged.
5. Persists validated ranking once; retries after persistence reuse it. Bank replacement before commit prevents stale output and triggers reranking against the current bank.
6. A small versioned sample set includes relevant, unrelated and misleading job descriptions for judging ranking quality before model selection; no unstated precision guarantee is assumed.
Status: Done (2026-12-09; branch `JDM-T06-ranking-samples`, by Ryan Fusco's agent, Ryan Fusco contributing to the Matcher per the Code Map; Done once this merges with CI green, the merge being gated on the required checks). Every criterion has passing unit tests: criteria 1 to 5 in `services/matcher/test_bank_ranking.py` and `test_ranking_lease.py` (bank read through EB-I03, one reservation per attempt, invented/duplicate/wrong-parent/nonfinite/out-of-range rows and generated text rejected, stable ties, persisted once and reused, bank replacement re-ranks); criterion 6 in `services/matcher/fixtures/ranking_samples/v1.json` (versioned: 4 relevant, 2 unrelated, 2 misleading synthetic descriptions with the expected top item and, for misleading ones, the trap) with `ranking_quality.py` and `test_ranking_quality.py` (lexical_v1 baseline: 4/4 relevant, 2/2 misleading, fooled 0). Deployed Bedrock verification is not an acceptance criterion; it waits on Bedrock quota (0 on this account) and dev ranks with `lexical_v1` (JDM-017, JDM-T14). Previously: In Progress. Ranking code merged in #50; verification in the deployed Matcher remains outstanding. JDM-T02 recovery code merged in #72. Scheduled recovery and deployed verification remain with JDM-T10. 2026-12-08 live note: the Bedrock ranking path cannot be verified on dev because the account has 0 Bedrock quota; the live path is lexical (JDM-T14), so Bedrock-only checks stay unit-test only.

### JDM-T07: Apply settings and create matches
Depends on: JDM-T06, WEB-T07, JDM-Q01, JDM-005/007/009, DB-I03/04/05
Acceptance criteria:
1. Per JDM-009, normalized literal substrings apply: intern matches Internship and Internal; missing Settings skips the user. Empty filters include all subscribed jobs; OR within include dimensions, AND across dimensions, exclusions win, and missing location never implies remote eligibility.
2. Rechecks authoritative ownership/subscription before new-match creation; filtered jobs incur no ranking calls.
3. Transaction creates the match, immutable snapshot, DB-I03 digest keys for the next strictly future hourly boundary or daily 13:00 UTC (including exact-boundary cases), and render-pending work consistently. The same conditional write copies `title`, `company`, and `location` from the snapshot to top-level match attributes. The JDM-T07 producer test must call match creation, reread the stored match, and assert all three equal their snapshot values, including after replay (DB-Q11).
4. Duplicate poll/queue execution creates no second match and does not reset delivery state or resend completed work.
5. Reject immutable snapshots above 128 KiB UTF-8 and serialized items above 300 KiB before the transaction. For subscription_backfill set the match deliveryMode to daily regardless of current Settings.
Status: Done (2026-12-07). #105 merged conditional Match creation, digest indexing, filters, replay guards and size-limit tests. AWS-40 tracks the live pipeline check.

### JDM-T08: Deliver stored render payloads safely
Depends on: JDM-T07, JDM-I03, JDM-Q02
Acceptance criteria:
1. Payload matches JDM-I03, has only validated IDs, and is at most 200 KiB; oversize is a visible terminal error.
2. Crash before send is recovered; crash after send may resend the same stored payload, which delivery deduplicates by request/generation.
3. Old generations cannot overwrite a newer render; only one render-changing operation per match is active until delivery is terminal. JDM-T08 fences stale generations at handoff. JDM-T09 enforces admission for regeneration against the Match renderStatus under JDM-I05.
4. Ranking is not repeated on queue-send failure; complete work is not automatically replayed by polling.
5. Follows DEL-018 at-most-once email: uncertain sends are not automatically retried; dashboard availability remains and no exactly-once email claim is made. DEL-T05 verifies uncertain sends in services/notifier/test_instant.py (test_3_a_crash_after_claiming_leaves_sending_and_is_never_resent).
Status: Done (2026-12-08). #117 tested render handoff, recovery and replay. AWS-40 verified three rendered matches and an empty render queue and DLQ on dev.

### JDM-T09: Add regeneration commands
Depends on: JDM-T08, WEB-T10, JDM-I05, JDM-Q01/02, JDM-007/010
Acceptance criteria:
1. Upload opt-in queues regeneration only after successful bank replacement and selects active, unexpired, unapplied matches.
2. Per-match regeneration authorizes ownership and uses retained posting details even when the original posting is gone.
3. Command retries with the same request ID do not create a second operation; new requests receive monotonically increasing generations.
4. Regeneration produces no new digest mark or email and keeps previous PDFs according to delivery's contract.
JDM-T09 also owns the DB-AP16 retry path for pending upload and per-match regeneration commands. The DB-I04 shared send-marker extension is accepted and the API writer merged in #76. The JDM-T09 consumer clears the marker under the lease on redispatch. Test both an API send failure and a lost acknowledgement against the same command identity.
Status: Done (2026-12-08). #126 merged (CI green on `main` at 43f6a3a) and deployed (run 48177622946). Both paths are verified live on dev: the 22:47 UTC recovery resent an unsent upload command, which fanned out and completed; and OPS-T14's smoke run (#132, 23:13 UTC) regenerated a match through `POST /matches/{postingKey}/regenerate`: generation 1 to 2, the active request released, the earlier PDF kept, no email. Note: on dev the API doesn't send the reference itself yet (OPS-Q16), so a command waits for the hourly recovery. Previously: In Progress (2026-12-08, PR #126, written by Ryan Fusco's agent for Luke Campbell). The Matcher consumes both commands: upload fan-out after the exact upload is the current bank (DB-AP13, DB-AP21, `fanoutCursor` per DB-AP22), per-match ranking of the retained snapshot with `reason=regenerate`, release of the active request at every final state, and DB-AP16 recovery of unsent commands. Each criterion and both retry cases have a unit test in `services/matcher/test_regeneration.py`. Remaining for Done: merge, deploy, and a live regeneration on dev (SYS-TC-09). 2026-12-08 live note (after deploy run 48177622946): the 22:47 UTC recovery run resent a pending, unsent `upload_regenerate` command, and the queue run fanned it out with 0 children (that student has no matches); the command ended `complete` with `matchQueueSentAt` set and no cursor or lease left. The per-match path (SYS-TC-09) is still to be checked live.
Live note (2026-12-08, Ryan Fusco's agent, OPS-T14 smoke run 23:13 UTC): a throwaway student's per-match regeneration (`POST /matches/{postingKey}/regenerate`, Idempotency-Key replayed once with the same requestId) went from generation 1 to 2 on dev, re-rendered, released the active request, kept the generation 1 PDF, and left `notifyStatus` unchanged (no email). On dev the API does not send the reference (`froop-dev-api` has no `MATCH_QUEUE_URL`), so the command waits for recovery; the script's `matcher_recovery` invoke sent it (DB-AP16 path). The upload path was verified the same evening (22:47 run).

### JDM-T10: Wire infrastructure, metrics and operating instructions

JDM-T10 deployment check: set the ranking lease below the match queue visibility timeout and verify the configured values together.
JDM-T10 runbook: inspect the failed record and repair the cause before an operator redrives match references from the DLQ. Existing Work and request IDs must be preserved on redrive.
A live ranking lease causes a duplicate reference to retry: on redelivery that reference may be the only one left after a worker crash. Repeated duplicates may reach the DLQ. Inspect the durable state and fence before redriving. A deliberate return to pending clears the queue stamp; recovery or a retry must claim it again.
Depends on: JDM-T05/T08/T09, OPS-I05, JDM-Q03, SYS-Q04
Acceptance criteria:
1. Wire Jobicy scraping, Matcher and the scheduled recovery/enrollment worker under OPS-I05. Configure its bounded page budget, durable cursor and least-privilege role. Scraper has no Bedrock permission or browser dependency.
2. Queue visibility/worker timeouts, partial-batch failures, bounded receives, DLQs and alarms match OPS-I05; missing config fails clearly.
3. JSON logs and metrics cover poll success/failure, matches, work age, deferred budget, invalid ranking and spend without resume/job bodies or sensitive fields.
4. Operating instructions explain seed, refresh, investigate failure, fix cause and redrive without duplicate matches; documented limitations include scan scaling, conservative budget accounting and email uncertainty.
5. Verify recovery resumes from a saved cursor and first enrollment sends committed references without duplicate matches.
Status: Done (2026-12-08). #118 provided the worker and recovery infrastructure, #120 the metrics and #121 the operating instructions. AWS-39 and AWS-40 verified enrollment, match creation and render handoff on dev.

### JDM-T11: Implement the Jobicy adapter and local discovery harness
Depends on: JDM-013; Luke's explicit scoped Phase 2 approval (2026-11-27).
Status: Done (2026-12-07). All six criteria are verified: `services/scraper/test_jobicy.py` and `services/scraper` pass in CI (`47 passed` in run `47735714635`, `discovery.yml`), [services/scraper/README.md](../../../services/scraper/README.md) documents commands, output shape, limits, and boundaries, and the deployed baseline run stored `264` postings quietly (`nextPollAt` cooldown bucket set, lease released). The live hourly schedule starts disabled by design until `AWS-36`; subsequent post-baseline passes remain tracked under `JDM-T13`. *Resolved 2026-12-08: the hourly schedules are on (AWS-36 Done, deploy run 48116310852).*
Acceptance criteria:
1. Free fixed-host engineering feed; no key, redirects, AWS calls or per-company polling.
2. Validate whole pages, preserve provider ID/link/attribution, safely convert HTML; bound response size and retries.
3. Persist each page atomically with its cursor and deduplicated IDs; resume after failures, reject cursor cycles, restart expired cursors without losing IDs.
4. Initial complete traversal is a quiet baseline; later new IDs enter a durable local pending set. Reads do not acknowledge or discard work.
5. Hourly new-pass cooldown, bounded pages/run, exclusive writer; no absence-based closure.
6. README gives commands, real output shape, limitations and downstream integration boundaries.
Implementation: services/scraper/jobicy.py; services/scraper/test_jobicy.py.
Validation: 12 Jobicy tests plus 25 existing tests pass locally; a live three-page baseline saved 246 jobs with zero pending alerts on 2026-11-27. No resources deployed or notifications sent.

### JDM-T12: DynamoDB discovery worker and deployable ingestion module
Status: Done (2026-12-07). Shared contracts (`DB-I04 amendment B revision 2`, `JDM-Q10`) were accepted and reconciled in `JDM-T13` (`#42`–`#45`); CI passes Python (`47 passed` in `services/scraper`, run `47735714635`) and Terraform checks (`infra/modules/ingestion`: `2 passed`), Deploy run `47729581038` pushed the shared-base `froop-scraper` image and deployed `froop-dev-scraper`, least-privilege IAM, queues/DLQ, alarms, and the disabled hourly schedule, and the live baseline invocation stored `264` postings plus `Source` `META` and `DISCOVERY` records. Ongoing post-baseline schedule enablement (`AWS-36`) and enrollment backfill remain under `JDM-T13`. *Resolved 2026-12-08: the hourly schedules are on (AWS-36 Done, deploy run 48116310852).*
Depends on: JDM-013/T11; JDM-Q07 shared amendments before deployment.
Scope: additive key helpers, fenced DynamoDB checkpoint/posting persistence,
SQS Lambda handler, container, hourly Scheduler/SQS/DLQ Terraform module,
existing-table dev composition, local emulator tests and account-owner runbook.
Acceptance criteria: quiet baseline; duplicate/retried pages never recreate pending
work; checkpoint advances only after durable writes; stale workers cannot write;
expired cursors restart safely; bounded invocations enqueue continuation; malformed
pages/timeouts leave recoverable state; least-privilege roles and observable failures.
No matcher, PDF/email, shared-table replacement, live apply, or teammate acceptance
is implied by this scoped authorization. Production deployment remains gated by
JDM-Q07 and account access. Shared CI integration is separately owned by operations.

T12 historical validation (2026-11-29): 53 offline Python tests passed on the pre-split tree; `deploy.yml` and `discovery.yml` now build the shared-base container and deploy to `froop-dev` under the accepted `DB-I04 amendment B revision 2` and `JDM-Q10` contracts.
Runbook: infra/README.md.

### Branch separation and consumer requests (2026-12-01)
Luke requested keeping Greenhouse off this branch. JDM-T01 code/catalog/checker
and its 25 tests now live on feature/JDM-T01-greenhouse-local. Historical task
records above remain intact. JDM-T11/T12 here use a provider-independent text
converter; no Greenhouse imports, tools, catalog or data are packaged. The current
Jobicy suite has 32 tests; prior 53-test results covered the formerly combined tree.
JDM-Q08/Q09/Q10/Q11/Q12 make the previously generic Q07 review concrete for API,
database, operations, delivery and shared scope owners. Their approval is pending;
no new user subscription/matching or delivery implementation is claimed.

### JDM-T13: Reconcile Jobicy with the reviewed shared contracts
Depends on: JDM-I01 amendment A, DB-I04 amendment B revision 2, JDM-Q10
Status: Done (2026-12-08). Backfill ran live on dev (AWS-39, AWS-40: 3 matches). Scheduled post-baseline passes are live: `froop-dev-jobicy-hourly` ran the scraper at :17 every hour from 18:17 to 21:17 UTC, each `complete` with `baselineComplete: true`; the 18:17 pass stored 89 new postings (`baseline: false`, `PostingsFound` 89) and later passes found 0. Checked read-only by Ryan Fusco's agent for Luke Campbell. Previously: In Progress (2026-12-07). The reviewed schema, enrollment (`#51`), and delivery (`DEL-028`) contracts are Accepted. PR `#42` removes reserved concurrency, PR `#43` adds transactional PendingDiscovery items, `#44`/`#45` align Source META, UTC `pubDate` / GSI1 indexing, 30-day retention, and eligibility queries, and `#51` adds first-subscription backfill. Deployed verification of scheduled post-baseline passes (`AWS-36`) and backfill execution remains open under JDM-T10. 2026-12-08 live note: backfill executed live on dev (AWS-39, AWS-40: a subscribed student's enrollment work produced 3 matches via manual recovery invokes); scheduled post-baseline passes still wait on AWS-36. *Resolved 2026-12-08: the hourly schedules are on (AWS-36 Done, deploy run 48116310852).*
Acceptance criteria:
1. Seed Source META, persist transactional pending items, and index baseline and new postings by the agreed publication timestamp; existing replay/fencing behavior remains safe.
2. Enforce retention/eligibility and at-most-daily sighting refresh; queries paginate and filter before the 25-match enrollment limit.
3. Consolidate dev state with the platform owner, remove reserved concurrency, preserve event-source limits, and require account-owner deployment approval.
4. Exercise index queries, transactional rollback, retries, expiry and source health in the existing test suite; document migration of revision 1 data before deployment.
5. Track subscription/backfill consumer work with Graham and Ryan; do not mark the email/PDF product complete when discovery alone passes.

**Matcher enrollment backfill (merged in `#51`, 2026-12-07).** Call `backfill_subscription(client, table, sub, created_at)` with the stored subscription creation timestamp. It returns up to 25 posting keys in publication order. A retry returns the committed selection even after a lost response or a change in the feed. Unsubscribing and subscribing again requires the new timestamp.

DB-I04 amendment C defines the atomic enrollment receipt and per-posting `discoveryOrigin`. DEL-028 routes backfilled matches to the dashboard and next digest. JDM-T10 schedules the worker alongside recovery.

### JDM-T14: Lexical ranking fallback for when Bedrock is unavailable (JDM-017)
Depends on: JDM-017 (Option A Accepted), JDM-I03, OPS-I01, OPS-I04
Status: Done (2026-12-08). All eight criteria are met by PR #122 (squash commit 4b036b6): `services/matcher/test_lexical_ranking.py` has one test per criterion 2 to 7, the Terraform tests in `infra/envs/dev/tests/composition.tftest.hcl` and `infra/modules/ingestion/tests/safety.tftest.hcl` pin criterion 1, and `infra/RUNBOOK.md` documents criterion 8. CI on `main` is green, it is deployed to dev (`MATCHER_RANKER=lexical`, deploy run 48084492399 attempt 2), and AWS-40 proves it live (3 matches ranked `lexical_v1`, rendered).
Acceptance criteria:
1. `MATCHER_RANKER` selects `bedrock` (default) or `lexical`. Any other value fails at start-up with a clear message. A Terraform variable `matcher_ranker` (ingestion module and `envs/dev`, default `bedrock`, validated) sets it, and a Terraform test pins the default.
2. In lexical mode, every candidate from `candidates()` gets exactly one score in [0, 1], with its parent unchanged. Scores are deterministic for the same bank and posting, and the result passes the published JDM-I03 validator.
3. In lexical mode, the Matcher makes no Bedrock call (`count_tokens` or `converse`) and no budget reservation. A test asserts both clients are never called.
4. The lexical ranking version (`lexical_v1`) differs from `ranking_v1`, so a saved payload from the other mode is never reused. A test switches modes and sees a re-rank.
5. Scoring follows JDM-017: title weight, BM25, normalization, roles and projects take their best bullet, categories their best skill, ties by ID. A test with a small bank and posting checks that a matching bullet outranks an unrelated one.
6. Realistic sizes: a posting the size of a live Jobicy description (about 15 KB) and the `long.tex` sample bank rank within 1 second, with no size parking.
7. Logs carry `rankerMode` and no job or resume text. The metric `LexicalRankings` counts lexical rankings (OPS-I04).
8. The runbook (step 14) documents the switch, the parser's `PARSER_MAX_LEFTOVER_SECTIONS=0` setting, and how to switch back.

### JDM-T15: External LLM API ranking option (JDM-017 Option B)
Original dependencies: JDM-017 Option B, an OPS-I03 amendment for a second secret (all three owners), the group's acceptance that resume and job text go to an outside provider, JDM-I03, JDM-I04
Status: Declined for the course (2026-12-08). Lexical ranking is live under JDM-T14. Reopening this proposal would require the external-provider privacy and secret approvals.
Acceptance criteria:
1. `MATCHER_RANKER=external` sends the existing ranking request (system prompt, job, candidates, forced `record_scores` tool) to the configured endpoint and model. The endpoint, model and secret ARN come from Terraform variables, and a missing one fails at start-up with a clear message.
2. An adapter maps the provider's reply to the Converse reply shape, and `validated_ranking` checks it unchanged. Tests cover a valid reply, a reply with prose instead of the tool, a missing or extra ID, a wrong parent, and an out-of-range score; each invalid reply parks as `invalid_ranking`.
3. Every call reserves budget through `froop_budget` first, using the external model's entry in the versioned price table. A missing price parks as `unknown_price`. Tests use a fake HTTP client: no network.
4. The API key is read from Secrets Manager at run time, only the Matcher's role can read that secret, and the key never appears in logs (a test checks the log lines).
5. A provider 429 or 5xx raises, so the record goes back to the queue (partial-batch failure) and a later delivery retries it; repeated failures reach the match DLQ.
6. The ranking version for this mode is `external_v1`, so payloads from other modes are never reused.
7. The runbook explains creating the secret by hand, setting the provider's spending limit, switching modes, and switching back.

