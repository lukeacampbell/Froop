# Job Discovery and Matching Architecture

Source: RFC 0001 (`architecture/inputs/Froop_inital_architecture.pdf`). See "Where Each Area's Material Is" in `planning/architecture/AGENTS.md` for this area's lane and pages. Items are `Proposed` until the owner accepts them. Accepted decisions override the Initial Architecture.

## Scope

**Owns:** Jobicy discovery and retained local Greenhouse tools; subscriptions as a domain concept; scheduled/manual discovery; posting identity and lifecycle; filtering, matching, ranking, cost accounting, and durable handoff to delivery. Luke Campbell owns this area; Ryan Fusco contributes to ranking.

**Does not own:** sign-in, public endpoints, settings and dashboard (Graham / web-app-and-api); resume parsing and term dictionary (Ryan / experience-bank); PDF rendering and email (Ryan / delivery); table definitions (shared database); provisioning and deployment (shared build-and-operation).

**Current scope (2026-11-27, JDM-013):** Jobicy is the intended deployed discovery source; Greenhouse stays a local tool. Shared source, identity, and UI amendments await the other owners under JDM-Q07. The following describes the superseded Greenhouse scope from 2026-11-18: No GitHub, Lever, Ashby, arbitrary careers pages, Chromium, Playwright, or LLM webpage extraction. A user-added source means a public Greenhouse board saved privately to that user, not an authenticated/private Greenhouse API. Initial Architecture below remains the historical baseline.

## Current Design Diagram

![Job Discovery and Matching: current design](architecture.png)

Source: `architecture.drawio`. The diagram shows the design **as it stands now**:
- **Solid borders:** the initial architecture or Accepted decisions.
- **Dashed borders:** Proposed or pending items.
- **Grey boxes:** parts that belong to other areas.

Keep it in step with this file (see "Keeping Area Diagrams Current" in `planning/architecture/AGENTS.md`).

## Initial Architecture

> **Frozen baseline.** This is RFC 0001 *as originally submitted* (`architecture/inputs/Froop_inital_architecture.pdf`), transcribed without changes. It is never updated when decisions change the design. The current design is in **Decisions** below, and the whole current system is in `architecture/revised-rfc/`.

- **Summary (p.1):** "Froop finds new internship/job postings and builds a tailored one-page resume for each match from the student's own words." "On a schedule, it checks a built-in catalog of GitHub internship lists and Greenhouse, Lever, and Ashby boards, plus any private pages a student adds. For each match, an AI model selects and orders the student's bullets and skills without editing a word"
- **Motivation (p.2):** "Internship postings are spread across hundreds of job boards" "It finds postings automatically and builds each resume only from text the student wrote."
- **Goal 1 (p.2):** "Be able to run the same sources twice and get no duplicate postings, even when two sources list the same job."
- **Goal 2 (p.2):** "See new postings from the catalog and from a private page we add, including one that needs JavaScript."
- **Non-Goals (p.2):** "No AI-written resume text, No sharing user-added sources between users"
- **AWS Services (p.4):**
  - EventBridge Scheduler: "Starts scrapes and digest emails on a schedule". Why: "No server running all day just to wake up a few times"
  - SQS: "Queues work between the scraper, matcher, and renderer". Why: "Handles bursts and retries failures without losing work"
  - Bedrock: "All LLM tasks (requirement extraction, advanced parsing, resume item selection)". Why: "Managed LLM with IAM; don't need to worry about GPU/server and can call whenever work is done"
  - ECR: "Chromium and LaTeX are too large for Lambda's zip limit"
- **Data Model, access patterns (p.5):** "Add a posting only if it's new"; "Find users subscribed to a source, then filter by their settings"; "Create a match once per user and posting; list a user's matches, newest first"; "Manage a user's private sources and subscriptions"; "List catalog sources; find matches waiting for a digest; cap Bedrock spend per hour"
- **Data Model, table design (p.5):** "postingKey: a hash of normalized company, title, and location, so the same job from two sources gets one key. Conditional puts block duplicate postings and matches." "Postings store title, company, location, full description, apply link, and the sources that listed them. Postings expire 30 days after last seen." "GSI1: a source's subscribers, and all catalog sources"; "LSI1: matches by created date"
- **API (p.6):** the sources, subscriptions, and matches endpoints (the full table is in `web-app-and-api/architecture.md`), and "409 - sources already added or already subscribed"; "429 - refresh requested too often"
- **Infrastructure as Code (p.7):** "The job catalog is data, so a seed script loads it from a JSON file in the repo."
- **Security (p.7):** "Job boards need no keys"
- **Observability (p.7):** "Every Lambda logs JSON to CloudWatch with the source and posting IDs, so we can trace one posting from scrape to email."
- **Demo steps 2, 3, 5 (p.8):** "Add a private careers page that needs JavaScript, then trigger a refresh. New postings from that page and from the catalog show up in the feed." "Trigger the refresh again. No new postings or emails appear, and a job listed on both a Greenhouse board and the GitHub list shows up once. (Goal 1)" "Point a source at a broken URL and show the alarm email while the other sources keep updating."
- **Risks (p.8):** "Using chromium in lambda, which Claude has said requires a large image and a lot of memory. None of us have used Bedrock yet."
- **Alternatives Considered (p.8):** "We considered Fargate but chose Lambda, because the work is idle most of the day, and container-image Lambdas can run Chromium" "We considered an LLM scraper for every source, but Greenhouse, Lever, and Ashby have JSON APIs that are cheaper and more reliable. We only use LLM extraction for pages users add."
- **Diagram, Job Discovery and Matching lane (p.3):**
  - "EventBridge Scheduler (per-source · catalog · digest)" → (1) → "SQS scrape (queue + DLQ)" → (2) → "Scraper (Lambda · Playwright image)"
  - EventBridge Scheduler → "Catalog dispatcher (Lambda · fan-out)" → SQS scrape
  - Scraper → "fetch" (3) → "Job sites (Greenhouse · Lever · Ashby · GitHub · JS)"
  - Scraper → (4) "new postings only (conditional put) · matches" → DynamoDB
  - Scraper → (5) → "SQS match (queue + DLQ)" → "Matcher (Lambda · cost cap check)"
  - Matcher → (6) → "Bedrock (split text · pick bullet IDs)"
  - Matcher → (7) → "SQS render (queue + DLQ)"
  - EventBridge Scheduler → "digest schedule" → Notifier

## Architecture Review

1. Multiple board formats and JavaScript scraping multiply failure modes and image size. Use one HTTP JSON adapter (JDM-001).
2. Hashing company/title/location merges distinct openings and changes identity when labels change. Use board token plus Greenhouse job-post ID (JDM-002).
3. A database write followed by SQS send can fail between steps. Persist resumable work and reconcile it; queue delivery is at least once (JDM-004).
4. New subscribers must receive existing active postings, not only globally new postings. Reconcile all active postings for a source on each successful poll (JDM-003).
5. AI ranking every job before filtering wastes budget. Apply explicit user filters first, then one structured ranking call per eligible user/posting/bank revision (JDM-005).
6. Checking spend after a call permits concurrent overspend. Reserve a conservative upper bound atomically before calling, and defer durably when unavailable (JDM-006).
7. A posting disappearing from a failed or incomplete response is not evidence it closed. Change availability only after a complete valid board response (JDM-002).
8. The original JavaScript and cross-provider demo no longer represents the requested product. SYS-Q04 records the group-level demo change; it does not block drafting this Greenhouse design.

## Decisions

Decision authority: JDM-001 records Luke's explicit instruction. The remaining choices are concrete recommendations made under Luke's request to use best judgment, kept Proposed where implementation or another owner's contract still needs agreement. The 2026-11-18 urgent-question pass records Luke’s decisions under his explicit request to answer assigned questions using best judgment. Ryan’s recorded acceptances are preserved; no agreement is attributed to Graham.

### JDM-001: Discover jobs only through the Greenhouse Job Board API
Status: Superseded for deployed discovery by JDM-013 (2026-12-02); the original 2026-11-18 acceptance remains historical and the local Greenhouse tools remain separate.
Date: 2026-11-18
Context: Luke requested Greenhouse only to simplify the project.
Decision: Use the public Job Board API, not Harvest. Fetch `GET https://boards-api.greenhouse.io/v1/boards/{board_token}/jobs?content=true`. GET access requires no authentication. Accept a board token or a recognized Greenhouse board URL; extract a validated token, then construct the API URL on the fixed host. Do not fetch arbitrary submitted URLs or follow redirects to arbitrary hosts. The provider supplies post IDs and descriptions. No browser or LLM is needed to extract listings.
Reasoning: One adapter removes browser packaging, website-specific selectors, and three other provider integrations while retaining discovery and tailored resumes.
Alternatives: General-purpose scraping and other providers are out of scope for this version.
Consequences: API help text, catalog data, scraper image requirements, demo and diagrams need the Greenhouse scope. Group-owned goal/demo wording is tracked in SYS-Q04. Board choice is explicit; this API is not a global search of every Greenhouse customer.
Evidence: [Greenhouse Job Board API](https://docs.greenhouse.io/job-board), Authentication and List jobs, checked 2026-11-18.

### JDM-002: Use stable provider identity and explicit availability
Status: Historical Greenhouse proposal. Deployed Jobicy identity and eligibility follow JDM-013 and DB-I04 amendment B revision 2.
Date: 2026-11-18
Context: Greenhouse-only discovery does not need fuzzy cross-provider deduplication.
Decision: `postingKey = gh:{boardToken}:{jobPostId}`; use the API's job-post `id`, not `internal_job_id`. Preserve the validated board token's spelling. Catalog sources use `gh:{boardToken}`; user-added sources use `private:{sub}:gh:{boardToken}`. Shared posting records contain only public job content; never expose another user's private source or subscription. The same board added through either route maps to the same posting. Distinct post IDs remain distinct, even if titles match.
Reasoning: Stable provider keys avoid accidental merging and make repeated discovery idempotent.
Alternatives: Company/title/location hashes and fuzzy merging are unnecessary and less reliable here.
Consequences: On a complete successful poll, upsert observations, set `lastSeenAt`, `expiresAt = lastSeenAt + 30 days`, and mark absent postings inactive for that board. Failed/oversized/malformed responses leave availability unchanged. Read paths check active state and expiry explicitly; TTL deletion is not the availability clock. Matches retain an immutable bounded posting snapshot. A reopened same-ID job does not create a second match or email. See DB-I04.

### JDM-003: One recurring dispatcher, with hourly board polling
Status: Superseded (2026-12-08) by JDM-013 and OPS-I05. Jobicy discovery and Matcher recovery each have a dedicated schedule. The original proposal below is historical.
Date: 2026-11-18
Context: Per-source schedules are extra lifecycle work for this small project.
Decision: One dispatcher runs every 15 minutes, enqueues due source polls (hourly by default), and resumes due work. Manual refresh uses the same queue with an atomic five-minute source cooldown. Start with a small curated Greenhouse catalog. User-added boards remain supported. API writes source/subscription records through the agreed JDM validation contract (JDM-I01); the seed script writes catalog entries. Scraper rechecks source existence and authorization scope before working. Digest scheduling remains delivery's separate concern.
Reasoning: A single dispatcher avoids creating/deleting schedules with every source and also handles deferred work.
Alternatives: One schedule per source is deferred until scale justifies it.
Consequences: A successful poll reconciles every active posting with current subscribers, rechecking authoritative subscriptions rather than trusting a stale subscriber index alone. This handles new subscribers, missing banks, and prior enqueue failures. Dispatcher uses paginated, filtered table scans initially, checkpointing across bounded invocations; this is a small-demo tradeoff, not a scaling claim. OPS-I05 covers resources and limits; DB-I04 covers access patterns. Failed sources are isolated and visible.

### JDM-004: Persist work before queueing; make retries safe
Status: Accepted. Accepted by: Luke Campbell (2026-12-05, Jobicy work persistence and recovery).
Date: 2026-11-18
Context: DynamoDB writes and SQS sends are not one transaction.
Decision: Store per-user work under `WORK#` before sending a match-queue reference. New-match work ID is deterministic for `(sub, postingKey)`; regeneration uses `(sub, postingKey, requestId)`. Queue messages refer to work IDs. Claim work with a conditional lease and fencing generation. Persist ranking output before delivery, then transactionally create/update the match and mark the work `render_pending`. Send the stored render payload and mark work `complete` only after SQS acknowledges. A bounded Jobicy recovery pass resumes unsent pending work, due deferred_budget work, waiting_bank work with a current bank, and expired ranking leases. JDM-T10 wires the schedule. Every state update checks lease ownership/generation; duplicate messages cannot overwrite newer work.
Reasoning: A crash can cause a repeated send, but cannot permanently lose a committed match. Saving ranking output also avoids needless repeat AI calls.
Alternatives: DynamoDB Streams/outbox infrastructure is deferred; silent best-effort enqueue is rejected.
Consequences: Renderer must deduplicate by `(sub, postingKey, docId, requestId)` and reject stale generations (JDM-I03). Only one render-changing operation per match is active at a time; regeneration waits until the prior delivery operation is terminal, preventing old workers replacing new PDFs. New-match conditional creation preserves one match per user/posting. Recheck subscription before starting a new match; regeneration authorizes the owned match instead. DLQ messages remain recoverable by operator redrive; exhausted attempts are `failed`, not automatically requeued forever. Delivery uses Ryan’s at-most-once email policy (DEL-018): an uncertain send is not retried automatically and may result in no email; the dashboard retains the result.

### JDM-005: Filter deterministically, then rank existing bank IDs in one call
Status: Accepted. Accepted by: Luke Campbell (2026-12-05, Matcher owner). Ryan Fusco endorsed the common relevance scale for roles and projects on 2026-11-23 (DEL-013).
Date: 2026-11-18
Context: Discovery and resume tailoring have different responsibilities.
Decision: All subscribed postings passing configured filters become candidates. Empty filters mean no restriction. Within title or location include lists use OR; across dimensions use AND; exclusions win. Match case-insensitive normalized plain text; do not infer remote eligibility from missing location. API settings schema must agree (JDM-Q01). Read the bank only through EB-I03; EB-I02 is deferred in v1 (JDM-008). Missing bank leaves work `waiting_bank`; exclude unclassified sections. One Bedrock call ranks role/project/bullet/skill IDs using the job description and bank, with no generated resume text or separate requirement-extraction call.
Reasoning: Explainable filtering limits AI spend. One ranking call is simpler than a separate extraction pipeline, and ID validation preserves the student's words.
Alternatives: AI decides whether a user qualifies, or rewrites resume bullets: rejected for opacity and verbatim risks.
Consequences: Ranking returns finite scores in [0,1], with one common relevance rubric across roles, projects, and their bullets. Validate all IDs against the same `docId`, parent relationships, uniqueness, allowed sections, ordering and score ranges. Stable ID breaks ties. Reject malformed/hallucinated output; one bounded retry reserves a fresh cost allowance, then visible failure. Job descriptions are untrusted data, never instructions or executable HTML. Recheck bank version before commit; changed bank returns to `waiting_bank`/rerank instead of rendering stale IDs. Requests over configured model input/output limits fail visibly rather than silently dropping resume sections.

JDM-T06 requests one EB-I03 addition from Ryan: current_document_condition(sub, doc_id) returns a DynamoDB ConditionCheck for the currently published document. The Matcher includes this in the transaction that checkpoints the result. A separate read leaves a race if a replacement publishes between the read and the write. Accepted by: Luke Campbell (2026-12-04, Matcher owner) for the current-document condition. Accepted by: Ryan Fusco (2026-12-06, EB-I03).

### JDM-006: Share conservative cost reservations; defer without a retry storm
Status: Accepted (Luke Campbell, delegated urgent-question answers, 2026-11-18)
Date: 2026-11-18
Context: Matcher and bank parser share the proposed hourly and daily caps.
Decision: JDM-I04 provides a shared reservation package to both callers. Reserve integer micro-USD against all three counters atomically before every attempt: $1/user/hour, $5/platform/hour, $1.50/platform/UTC day, configurable per OPS-002/010. Use a configured model price and an upper bound from input tokens plus maximum output tokens. Each attempt gets a unique reservation ID; uncertain outcomes remain charged conservatively and cannot be reused for another invocation. Record actual usage separately; no refund in v1. Missing/unknown pricing fails closed.
Reasoning: Conservative accounting is simpler than safe refund/reconciliation and prevents concurrent calls from passing independent checks.
Alternatives: Check-after-call and SQS retrying until midnight are rejected.
Consequences: When denied, persist `deferred_budget` and `nextAttemptAt` at the latest reset among the exhausted windows, then acknowledge SQS. Dispatcher resumes later. A single call larger than a whole cap becomes `blocked_configuration`, not an infinite daily retry. Bank-ready work and backlog use oldest-due-first ordering within bounded pages. $1.50/day can consume $46.50 in a 31-day month; it is not a guarantee that total AWS charges fit $50. Parser and Matcher use the same shared package (EB-004, DB-I04); model choice remains an OPS configuration decision.

### JDM-007: Preserve delivery's ranked payload, digest and regeneration behavior
Status: Accepted (Luke Campbell, delegated urgent-question answers, 2026-11-18)
Date: 2026-11-18
Context: DEL-010/011/014 already describe Ryan's expected Matcher behavior.
Decision: Supply the ranked shape in JDM-I03. New hourly/daily matches get the DB-I03 digest mark atomically with creation. Regenerations get no new digest mark and no email. Upload-triggered regeneration selects owned, unapplied matches whose postings are active and unexpired; per-match regeneration uses the retained posting snapshot even when the posting has closed. Read current bank and emit `reason: regenerate`.
Reasoning: This preserves Ryan's product behavior while making retry and stale-version handling explicit.
Alternatives: Regenerate every historical match automatically: rejected because users may already have submitted those resumes.
Consequences: Luke accepts DEL-010/011/014/017/020 and JDM-I03. At creation, hourly matches target the next strictly future UTC hour; daily matches target the next strictly future 13:00 UTC. At exactly a send boundary, target the following window to avoid racing its reader. Set `GSI2PK=DIGEST#hourly#{YYYY-MM-DDTHH}` or `DIGEST#daily#{YYYY-MM-DD}` and `GSI2SK={sub}#{createdAt}#{postingKey}` atomically with the match, following DB-I03. Instant matches and regeneration requests get no new digest keys. UTC timing avoids per-user timezone scheduling; it deliberately shifts local clock time with daylight saving. Shared database acceptance remains pending.

### JDM-008: Close the urgent delivery, bank and identity handoffs
Status: Accepted (Luke Campbell, delegated urgent-question answers, 2026-11-18)
Date: 2026-11-18
Context: Ryan accepted JDM-I03/I04 and supplied DEL-020, but Luke’s responses were blocking delivery and parser planning.
Decision:
- **DEL-Q15:** use **postingKey = gh.{boardToken}.{jobPostId}**. This overrides only the colon-delimited posting-key spelling proposed in JDM-002; source IDs are unchanged. Board tokens cannot contain dots under JDM-I01 and job-post IDs are decimal strings, so the parts are unambiguous. There is no deployed data migration in this planning-only repository.
- **DEL-Q13:** accept ranked role/project/bullet/skill IDs with comparable scores, request ID/generation checks, digest marks and the regeneration rules in JDM-007/I03. At-most-once email (DEL-018) can miss an email after an uncertain send; do not silently retry it. Users can still retrieve the resume from the dashboard.
- **EB-I03:** accept the bank package as the Matcher’s sole bank-access interface, excluding unclassified items. Defer EB-I02 and canonical-term dictionaries in v1, as Ryan requested; no required dictionaryVersion on new matches until that feature returns.
- **DB-Q05/08:** preserve an immutable bounded posting snapshot on each match; retain PDF history in the S3 match folder per DEL-009, with only the current pdfKey on the match. No growing history array or extra history item type.
Reasoning: These choices align with the consumers’ existing work, eliminate a dictionary dependency and duplicate history storage, and settle a single key spelling before code exists. Dots simplify URL handling; this is a naming convention, not a claim that colons are forbidden in S3. URL construction/signing must remain consistent for every field.
Alternatives: Fuzzy identity, dictionary normalization now, and a second PDF history store add work without helping the current Greenhouse demo.
Consequences: JDM-I03/I04 are agreed at the producer/consumer boundary. Shared DB/OPS proposals retain their required group approval. JDM-005 is Accepted and JDM-002 is marked Historical. The implementation plan and current RFC carry these resolved details.

### JDM-009: Settle source IDs and filter matching for the API
Status: Accepted (Luke Campbell, delegated urgent-question answers, 2026-11-18)
Date: 2026-11-18
Context: Graham added WEB-Q04 and WEB-Q06 after the original urgent answers; DB-I05 now defines the settings schema.
Decision: Catalog source IDs are gh.{boardToken}; private source IDs are private.{ownerKey}.gh.{boardToken}, where ownerKey is unpadded base64url of the UTF-8 Cognito sub. Preserve board-token spelling. This overrides only the source-ID spellings in JDM-002; posting keys follow JDM-008. Authorize using the source record’s ownerSub, never by trusting a decoded path segment.
Decision: Filters use literal substring matching after Unicode NFKC normalization, case folding, trimming and collapsing whitespace on both term and field. No regex, stemming, synonym dictionary or whole-word requirement. Thus intern matches Intern, Internship and Internal; the latter is a known false positive of this deliberately simple rule. Title exclusions take precedence; OR within each include list and AND between title/location dimensions. Empty includes impose no restriction. A missing location fails a nonempty location filter, and is never inferred to mean remote.
Reasoning: One separator convention simplifies route construction; base64url keeps any valid sub unambiguous without assuming its character set. Substring matching makes Graham’s intern default useful with no dictionary dependency, at the cost of some visible false positives.
Alternatives: Colon-separated IDs, UUID-only assumptions, whole-word matching and semantic classification add either inconsistent handling or unnecessary complexity for this version.
Consequences: Luke accepts DB-I05 as a reader/co-owner: daily delivery, titleIncludes=[intern], empty remaining filters, 20 terms/list and 1–60 trimmed characters/term. Missing Settings means no matching work, not implicit defaults. Existing matches keep their original delivery mode. DB-I05 still needs Ryan’s acceptance. JDM-I01 remains Proposed pending Graham’s agreement to the final source contract.

### JDM-010: Route regeneration through persisted JDM work
Status: Accepted (base intake: Luke, Ryan and Graham; JDM-I05) (Luke’s concrete answer to WEB-Q03). Ryan Fusco agrees (2026-11-19). Graham Cohick agrees (2026-11-19; WEB-013), and asks which record triggers upload regeneration (WEB-Q08).
Date: 2026-11-18
Context: WEB-T10 needs a durable way to retain the upload choice and reach the Matcher. The parser already publishes the current bank through its package.
Decision: Use JDM-I05 below. The API persists an upload-regeneration work record only when regenerate=true, keyed by the authenticated sub and docId, before returning the upload response. JDM’s existing dispatcher waits for that exact upload to become the successful current bank, then expands it into per-match work. The parser does not send a second regeneration event. Per-match API requests persist work before best-effort match-queue enqueue; dispatcher recovery covers a failed enqueue.
Reasoning: Reusing the existing work store and dispatcher avoids a new queue, event service or parser-to-Matcher callback. The choice cannot disappear with a failed message send, and a failed upload cannot regenerate against the old bank.
Alternatives: API fire-and-forget queue messages lose intent on failures; parser-triggered fanout adds a second owner and duplicate-trigger path.
Consequences: Graham must agree API writes/idempotency semantics; Ryan must agree per-upload status lookup through EB-I03. DB-I04 and OPS-I05 must include these work fields/API permissions before implementation. Their base-intake acceptances are recorded in JDM-I05; the clarification in JDM-011 remains pending.

### JDM-011: Clarify the upload regeneration trigger
Status: Accepted (2026-11-23). Proposed by Graham Cohick in WEB-013; Luke Campbell agrees (2026-11-21); Ryan Fusco agrees (2026-11-23), including the expiry alignment, and amends EB-019 to match.
Date: 2026-11-21
Context: EB-019 describes one record, which conflicts with durable command recovery in JDM-I05.
Decision: The WORK record is the only regeneration trigger. The upload record's regenerate flag records the student's choice for display. The API calls create_upload, then conditionally persists regen-upload:{docId} before returning the POST form when opted in. If persistence fails, return a retryable error without the upload form; an unused upload can expire safely. Resolve uncertain writes using the same docId/workId before acknowledging success. No work record means no regeneration; the parser never dispatches it.
Reasoning: Recovery already scans durable work. This avoids a second scan of bank records and makes a failed queue send recoverable without requiring a transaction across package boundaries.
Consequences: Continue waiting for that exact docId to parse successfully and become current. Proposed alignment with EB-019: a reported expired/failed upload terminates the command without fanout; retain the existing 24-hour timeout only as a fallback for a nonterminal upload. Superseded uploads also do not regenerate. Ryan confirmed EB-019 wording and the expiry alignment (2026-11-23, EB-019 amendment); the DB-I04 regeneration amendment still needs group approval.

### JDM-012: Keep the safety mechanisms; review complexity at November end
Status: Accepted (Luke Campbell, delegated answer, 2026-11-21)
Date: 2026-11-21
Context: JDM-Q04 asks what to simplify if JDM-T02/T04 slip.
Decision: Review progress on 2026-11-30. Keep pagination, durable work recovery, conditional generation ownership and atomic budget reservations for now. If the vertical slice is late, defer optional scope first; propose any state-machine simplification for consumer review before implementation.
Reasoning: A small source catalog does not prove the shared table fits in one scan page. Queue visibility alone does not prevent a stale worker from committing. Removing either safeguard now risks lost work or duplicate spend.
Consequences: This is a planning checkpoint, not a scheduled automation or approval to enter Phase 2. No new service or implementation task is added.

### JDM-013: Use a shared Jobicy feed for deployed discovery

- Status: Accepted for deployed provider scope (2026-12-02). Luke confirms the scope here; Graham and Ryan's existing dated JDM-Q12 answers below provide the group agreement. Schema and deployment amendments remain Proposed under JDM-Q09/Q10.
- Supersedes: JDM-001's deployed provider choice. Greenhouse adapter/catalog remain local tools. Existing cross-area contracts remain unchanged until amended.
- Decision: one public engineering feed, hourly fresh passes away from minute zero, complete cursor traversal, durable ID deduplication, quiet initial baseline. Keep original Jobicy links and attribution. No paid credentials.
- Reasoning: request volume follows feed pages, not 7,363 company boards or individual users. This reduces discovery work without claiming a measured AWS bill or complete employer coverage.
- Limitations: remote-only coverage; seven-day discovery window; delayed publication (documentation says three hours in its pagination section). Absence is not proof of closure. Do not apply JDM-002's Greenhouse absence rule to this feed.
- Implementation approval: JDM-T11 local adapter/collector/tests, explicitly authorized by Luke. Local SQLite is a test harness, not a replacement for the shared DynamoDB design. No infrastructure deployment or automatic emails are part of this task.
- Reference: https://jobicy.com/jobs-rss-feed (reviewed 2026-11-27).

### JDM-014: Implement the AWS discovery slice with durable checkpoints

Status: Accepted for Luke's scoped implementation (2026-11-29 explicit request).
Shared schema and operations rollout remain pending JDM-Q07; no other owner's
acceptance is claimed.
- Decision: use single-table conventions and an additive discovery checkpoint;
  fenced transactional posting writes before advancing the cursor; durable pending
  discovery markers. SQLite remains only the local harness.
- Decision: hourly Scheduler at minute 17 UTC -> SQS -> container Lambda. SQS
  retries and DLQ handle failures; bounded invocations send continuations after
  checkpoint/release. Lease 180s outlasts the 120s Lambda timeout. One fresh pass
  per UTC-hour bucket avoids scheduler jitter accidentally skipping an hour.
- Reason: preserve discovery progress across crashes and avoid a separate
  scheduler Lambda for this single fixed feed. No per-company dispatch is needed.
- Deployment: ingestion module consumes existing table, image and SNS topic.
  Runtime roles are restricted to Jobicy keys/queue/logs. Initial schedule off;
  manual protected GitHub deployment of this slice pending shared rollout review.
  This scoped workflow does not replace OPS-005's future full-repo deployment.
- Boundaries: no live apply, shared table/bootstrap replacement, matcher, or
  notification send. DB-I04 amendment B defines the concrete proposed fields.

### JDM-015: Luke's decisions on the Jobicy follow-ups (2026-12-02)
Status: Accepted (`JDM-Q12` scope agreed 2026-12-02; cross-area contracts `DB-I04 amendment B revision 2`, `DB-I05 amendment A`, `JDM-I01 amendment A`, `DEL-028`, and `OPS-I05 amendment B` subsequently accepted by all named owners). Accepted by: Luke Campbell (2026-12-02).

Luke Campbell authorized making these decisions using best judgment. His 2026-12-02 agreement
is recorded here, and the subsequent shared database (`DB-I04` revision 2/C/D) and operations
(`OPS-I05`) acceptances are recorded in their authoritative areas.

- **JDM-Q08 / WEB-015:** accept one fixed catalog feed and explicit opt-in through
  subscriptions. No private-board or refresh endpoints. Accept a new subscriber's
  last seven days of postings, newest 25 *after* their filters; use normalized UTC
  **publishedAt**, not firstSeenAt. Reason: a late import must not make an old job
  look newly published. Retried enrollment does not recreate matches. Baseline
  discovery stays quiet; enrollment backfill is a separate operation.
- **Delivery choice:** accept dashboard + next digest for initial backfill, with no
  instant backlog burst. Keep the shared default daily as DB-I05 specifies, while
  preserving the existing user-selectable instant mode for genuinely new matches.
  Backfill routing confirmed by Ryan Fusco (2026-12-06, DEL-028: dashboard and next digest
  only); this does not change the render payload or silently rewrite their Settings.
  *Ryan Fusco's answer (2026-12-06): confirmed. Backfilled matches go to the dashboard and the next digest, never an instant burst of emails, and the student's Settings are not changed. Delivery's side is DEL-028.*
- **Student defaults:** accept DB-I05 amendment A's five title terms for newly
  created Settings only. Reason: internship-only defaults unnecessarily suppress
  junior roles. Existing literal-substring matching is unchanged; the defaults
  are not a proof of SWE/entry-level suitability and remain user-editable.
- **JDM-Q09:** select separate PendingDiscovery items, created transactionally
  with new post IDs, so GSI1 can index every posting by publication time. Add the
  feed's Source META seed and 30-day rolling posting retention; preserve no TTL
  for pending work. Expiry is retention, never evidence of employer closure.
  Explicit provider-aware eligibility replaces the old active-field assumption.
  DB-I04 amendment B revision 2 in `database/architecture.md` was accepted by all three owners on 2026-12-02 (PR `#6`), including publication-time ordering (Ryan Fusco) and provider-aware eligibility (Graham Cohick).
  *Note (2026-12-07): earlier 2026-12-02 review notes about Graham/Ryan confirmations are now overtaken by `DB-I04 amendment B revision 2` and `DB-I04` amendments C and D acceptance.*
- **JDM-Q10:** use one shared dev state key, `froop/dev/terraform.tfstate`; remove
  reserved concurrency while retaining event-source maximum 2 and fenced leases;
  require Ryan's approval on the protected froop-dev environment before deployment.
  Reason: avoid overlapping states and new-account reservation failures. Record
  the manual workflow as temporary until OPS-T06 absorbs its checks and deploys.
  No AWS application or schedule enablement is authorized by these decisions.
- **JDM-Q11:** accept copying attribution/applyUrl into the immutable match snapshot,
  with Ryan's recorded Jobicy labeling. Reason: a digest must not depend on a
  posting still existing. Preserve requestId/generation and at-most-once delivery.
- **JDM-Q12:** confirm the recorded shared remote-only Jobicy scope and controlled
  demo. No EC2/Playwright in this version; it remains a future coverage alternative.
- **EB-Q14:** choose a versioned price table and pure upper-bound conversion helper
  in the shared reservation package. Both callers use the same model/region/version
  entry; missing pricing fails closed and integer micro-USD rounds upward.

Implementation order after the shared contract is agreed: amend DB/key/retention
behavior and tests; amend dev deployment configuration; then implement subscription
backfill and per-user matching work, followed by budget/ranking/render handoff.
The already merged implementation does not yet implement these revisions.

### JDM-016: Metrics and logs through froop_logging; Matcher input bound (Accepted, 2026-12-08)
Status: Accepted. Proposed by Ryan Fusco's agent (2026-12-07). Accepted by: Luke Campbell (2026-12-08, reported by Ryan Fusco); built in #120, merged by Luke Campbell (180481d).

What `JDM-T10` criterion 3 and `OPS-Q15` led to, and what the code taught:

- **Who emits what.** The reservation package (`libs/froop_budget`) emits `BedrockSpendMicroUsd` once per newly reserved call (the reserved upper bound, in micro-USD, never on `already_reserved`) and `DeferredWork` once per deferral, both with a `Caller` dimension. A metric failure is logged and never changes a reservation's result. The parser therefore also emits spend now. The Matcher emits `Matches` (one per committed match) and `InvalidRankingOutput` (one per rejected model output), the scraper emits `PostingsFound`; all are standard metrics with no dimensions, as `OPS-T08` and the dashboard expect.
- **Not standard, still emitted.** `FailedRecords` (scraper and Matcher) keeps its `FunctionName` dimension because the `froop-dev-*` error alarms read it. `RecordsProcessed`, `RecoveryPages`, `RecoverySweepSeconds`, `WorkAgeSeconds` (age of the work when ranking starts) and `ExpiredPostings` are custom `Froop/Matcher` metrics. `ExpiredPostings` lost its `sourceId` dimension: `emit_metric` refuses identity keys as dimensions, and `sourceId` stays a log field.
- **Spend is an upper bound.** `BedrockSpendMicroUsd` is the reserved bound (OPS-002 conservative accounting), not billed cost, so the alarms at 80 percent of the caps trip early by design.
- **Other Matcher log lines.** `ranking_lease.py` (record failures, now with error type and file:line only), `match_dispatch.py` and `render_handoff.py` also write through `froop_logging` now, with codes and hashed keys only, so every Matcher line carries `service`, `environment` and, where known, `requestId`.
- **Numbers read back from DynamoDB are `Decimal`.** `WorkAgeSeconds` subtracts the item's `createdAt` (a `Decimal`) from Lambda's `time.time()` (a `float`), which raises `TypeError` unless both are converted to `float` first. Luke's review of #120 caught it, and a test now uses a float clock with a `Decimal` `createdAt`. Any new arithmetic on read-back numbers needs the same conversion.
- **Criterion 4 (operating instructions)** is not written by this change; it is #121.
- **Matcher input bound (lesson from #119).** `MATCHER_MAX_INPUT_TOKENS` is sized for the UTF-8 byte fallback, because Nova Micro rejects `CountTokens`, so the Matcher reserves with `len(json bytes) + MATCHER_REQUEST_OVERHEAD_TOKENS` instead of a real token count. That over-counts, so a real posting plus bank can exceed a bound that a true token count would pass. Revisit the bound, and switch back to `CountTokens`, if the model changes.

### JDM-017: Contingency: rank without Bedrock when the account has no Bedrock quota (Option A Accepted, Option B declined for the course, 2026-12-07)
Status: Option A (lexical ranking fallback, JDM-T14): Accepted by: Luke Campbell (2026-12-07), as JDM owner (via Antigravity at Luke's instruction). Proposed by Ryan Fusco (2026-12-07). Option B (external LLM API, JDM-T15): declined for the course on 2026-12-08. AWS-40 verified the lexical path on dev. A second provider would require a new secret and agreement to transmit student data.

**Why.** The 2026-12-07 live smoke test (tracker AWS-40) parked every ranking with `ThrottlingException`. Service Quotas shows the Froop account at 0 on-demand and cross-region requests per minute, tokens per minute and **tokens per day** for Amazon Nova Micro, and for every other Bedrock model. AI21 Jamba 1.5 has 1 request per minute but 0 tokens per day too. A direct 5-token `converse` call to Nova Micro and to Jamba 1.5 Mini both returned "Too many tokens per day". AWS hasn't answered the support case. Without Bedrock, no Match is created and nothing downstream runs.

**Decision.** Add a second ranker behind configuration, used only while Bedrock can't serve:
- `MATCHER_RANKER` = `bedrock` (default) | `lexical`. It is set by a Terraform variable `matcher_ranker` (ingestion module and `envs/dev`, default `bedrock`), so dev switches through `TF_VARS_JSON` with no code change (OPS-I01).
- The lexical ranker returns the same thing the model does: one score in [0, 1] for every candidate from `bank_ranking.candidates()`, with its parent unchanged. The existing shaping code turns those scores into the JDM-I03 payload, so the Renderer, the Notifier and the dashboard don't change.
- **Scoring:** the job's title (weighted 2×) and description are tokenized (lowercase, alphanumeric, a short stop-word list, `+`, `#` and `.` kept for terms such as `c++`, `c#` and `node.js`). Each candidate's own text is scored with BM25 against the job's terms, and scores are divided by the job's best candidate score so they fall in [0, 1]. A role or project scores the larger of its own fields and its best bullet. A skill category scores its best skill. Ties order by ID, as now.
- **No Bedrock call, no reservation, no spend** in lexical mode. The CountTokens and input-size checks are skipped, since nothing is sent anywhere.
- **The student's words are never changed:** the ranker only scores and orders existing bank items, as the model does (RFC non-goal "no AI-written resume text").
- **The ranking version** is `lexical_v1`, not `ranking_v1`. A saved payload from one ranker is therefore never reused by the other, and switching back to Bedrock re-ranks.
- Each lexical ranking emits a `RankerMode` log field and a `LexicalRankings` metric (OPS-I04), so it's visible which ranker produced a match.

**The parser needs no change.** When Bedrock fails, a leftover section stays `unclassified` and the upload still reaches `parsed_with_unclassified` (EB-020, `services/parser/classify.py`). Set `PARSER_MAX_LEFTOVER_SECTIONS` to 0 while Bedrock is unavailable, so the parser doesn't reserve budget for calls that can't succeed. Jake's-template resumes, which the demo uses, have no leftovers.

**When to switch.** If Bedrock still fails the 5-token test on the morning of 2026-12-08, set `matcher_ranker` to `"lexical"` in `TF_VARS_JSON`. Also add a `parser` object there that copies the defaults in `infra/envs/dev/variables.tf` with `max_leftover_sections` set to 0; Terraform needs every field of the object. Then deploy and re-run the smoke test (AWS-39 to AWS-42). Switch back by removing both keys once the quota arrives.

**Option B: rank through an outside LLM API (`MATCHER_RANKER=external`).** Added at Ryan Fusco's request (2026-12-07) as a second contingency, for when keyword ranking isn't good enough for the demo. It keeps the model-based ranking that JDM-005 describes; only the provider changes.
- **How it works:** the Matcher sends the same request it builds for Bedrock to an LLM provider's HTTPS API: the system prompt, the job, the candidates, and the same `record_scores` tool with the tool choice forced. An Anthropic Messages API model such as `claude-haiku-5-5` is one example; the provider and model are configuration, not code. A small adapter turns the provider's reply into the Converse reply shape, so the existing `validated_ranking` checks it unchanged: every candidate scored exactly once, parents unchanged, scores in [0, 1]. The render payload, the Renderer and the dashboard don't change.
- **Configuration (OPS-I01):** `matcher_ranker = "external"`, `matcher_external_endpoint`, `matcher_external_model`, and the secret's ARN, all set through `TF_VARS_JSON`. Nothing is hard-coded.
- **Cost:** every call still reserves budget through `froop_budget` (JDM-I04) before it is sent. The provider's per-token prices go into the versioned price table, under the external model's ID, as for Bedrock, so the same hourly, daily and per-user caps hold. A missing price blocks the call (`unknown_price`), as now. The prices must be checked against the provider's price page on the day they are set.
- **Size and retries:** the request is counted the same conservative way (UTF-8 bytes plus overhead), so `matcher_max_input_tokens` still applies. A 429 or 5xx from the provider is retried by the existing queue redelivery, and an invalid reply parks as `invalid_ranking`, exactly as with Bedrock.
- **The secret:** the API key lives in a new Secrets Manager secret, created by hand like the signing key (OPS-014), never in the repository, CI or `TF_VARS_JSON`. Only the Matcher's role can read it, and the key never appears in logs.
- **Network:** the Matcher Lambda is not in a VPC, so it can reach the provider over HTTPS with no infrastructure change.
- **The student's words are still never changed:** the provider only returns IDs and scores, and `validated_ranking` rejects anything else.

**What Option B needs before it can be built,** because it reverses two agreed rules:
1. **A second secret.** OPS-I03 and OPS-014 say the CloudFront signing key is the only secret. That needs an OPS-I03 amendment accepted by all three owners.
2. **Resume and job text leaving AWS.** The candidates' bullet text and the job description go to a third party. Every bank owner and the group must accept this as a privacy change, and the provider's data-retention terms must be checked: the provider should not train on, or keep, API inputs beyond its abuse-monitoring window. The dashboard or the demo should say that ranking ran through an outside provider.
3. **A provider account and key,** paid for by a team member, with a spending limit set at the provider as well as Froop's own caps.

**Choosing between A and B.** Option A (keyword ranking) needs only JDM-017's acceptance and no new secret, so it is the default fallback for the demo. Option B gives model-quality ranking, but it needs the three agreements above and a provider key, so it fits if the demo must show semantic matching and the team accepts sending resume text outside AWS. Both sit behind the same `MATCHER_RANKER` switch, so a team can build A first and add B later. The parser can use the same provider for leftover classification later; it isn't needed for the demo, since leftovers already fall back to `unclassified`.

**Alternatives considered:**
- **Another Bedrock model.** Rejected: every model on the account has 0 tokens per day.
- **Cross-account Bedrock in a teammate's account.** Kept as a fallback only: it reverses OPS-Q13, needs an assumed role and new IAM in two accounts, and only works if that account has quota.
- **An embedding model inside the Matcher image** (for example a small sentence-transformer). Rejected for now: a larger image, slower cold starts, and no time before the demo. Lexical ranking can be replaced by it later behind the same switch.
- **An outside LLM API.** Option B was considered and declined for the course. It is slower to adopt because it needs a second secret and resume text leaving AWS, each a change the owners must accept.

**Consequences:**
- Ranking quality is keyword overlap, not semantic. A bullet that describes the right skill in other words scores low. The demo should say plainly that ranking ran in keyword mode because the Bedrock quota was still pending.
- JDM-T06's acceptance (structured Bedrock ranking) is unchanged. JDM-T14 adds a mode beside it and removes nothing.

## Interfaces

### Provides

#### JDM-I01: Greenhouse sources, subscriptions and refresh
Status: Accepted
Consumers: web-app-and-api
Contract: Shared source validation accepts a token matching `[A-Za-z0-9_-]{1,128}` or HTTPS board URL on `boards.greenhouse.io` / `job-boards.greenhouse.io` with a single token path. Reject arbitrary hosts, credentials, ports, extra paths and unsupported providers; token input handles boards not covered by the URL parser. Catalog/private IDs follow Accepted JDM-009; this overrides the old JDM-002 spellings. API derives `sub` from JWT, writes sources/subscriptions (DB-I04), and authorizes catalog access or private-source ownership. Refresh persists `nextPollAt=now` subject to cooldown before best-effort queue send, so dispatcher recovers failed sends. Deletion disables future work; unsubscribe does not delete historical matches. 400 invalid source, 404 missing/not owned, 409 duplicate, 429 cooldown. Returns source state and `lastSuccessAt`/`lastErrorCode`; errors contain no resume data. Subscription creation takes effect by the next successful poll.
Accepted by: Luke Campbell (2026-11-18, provider), Graham Cohick (2026-11-19, consumer: web-app-and-api, including the JDM-009 ID format).

#### JDM-I01 amendment A: Fixed Jobicy feed and enrollment
Status: Accepted by Luke Campbell and Graham Cohick (2026-12-02, PR #6).
First-subscription backfill ownership remains open for WEB-T07. The old Greenhouse contract above
is historical for this deployed provider and is not permission to implement its
private-board endpoints.
- GET /sources returns one catalog source jobicy.engineering; private is empty.
- Subscribe/unsubscribe uses the authenticated user's existing subscription path;
  no automatic enrollment, private-source create/delete or manual-refresh routes.
- META contains display/provider fields plus lastSuccessAt/lastErrorCode copied by
  the worker; the API need not expose DISCOVERY cursors or lease fields.
- On first subscription, select unexpired provider-eligible jobs published in the
  previous seven days, newest 25 passing filters, ordered by canonical UTC
  publishedAt and postingKey. Keep paging until 25 matches or the window ends;
  do not select 25 before filtering. Create durable idempotent per-user work.
- Initial backlog appears in the dashboard/next digest; new discoveries obey the
  user's configured delivery mode. Ryan confirms instant-user backfill routing
  before implementation. Unsubscribe stops new work, not historical matches.
  *Ryan Fusco (2026-12-06): backfill routing confirmed (dashboard and next digest only); see DEL-028 in delivery.*
- DB-I04 amendment B revision 2 supplies the required catalog/postings queries.

Accepted by: Luke Campbell (2026-12-02, provider), Graham Cohick (2026-12-02, consumer: web-app-and-api; PR #6 approval). Both owners have accepted. One point Graham Cohick raised in that approval is still open and doesn't block this acceptance: the amendment doesn't say which side creates the backlog work on a first subscription, the API or the worker. WEB-T07 stays Blocked until it does.

*Graham Cohick's answer (2026-12-05), as web-app-and-api owner: the worker creates the backlog work, not the API. `POST /subscriptions/jobicy.engineering` writes only the Subscription item (WEB-T07) and writes no Work items, so the API needs no Matcher code or Work-item permissions. A scheduled job-discovery-and-matching run finds subscriptions with no `backfill:` receipt and calls `backfill_subscription` (PR #51), then sends the references through the normal sender. A new subscriber may wait up to one run for their backlog, which is fine for this version. The schedule and its permissions go in the same OPS-I05 amendment as the resumer.*

*Ryan Fusco's answers (2026-12-02), as delivery owner and database/operations co-owner:*
- *Backlog routing for students on instant mode: every match created by the first-subscription backlog is stored with its own `deliveryMode=daily`, whatever the student's setting. Delivery already follows each match's own `deliveryMode`, never the student's current settings (DEL-T04 criterion 6), so this needs no delivery change. An instant-mode student gets one digest of up to 25 backlog matches, not 25 emails. Postings discovered later follow their setting. If digests are left out of the demo, the backlog shows on the dashboard only.*
- *Cost: one new subscriber can cause up to 25 ranking calls and 25 renders. The per-user and platform caps (OPS-002, OPS-010) defer anything over budget, so this is safe, only slower for a large backlog.*
- *JDM-T13 additions (Ryan's JDM-Q10 follow-ups 4 to 7, not yet in its criteria):*
  - *amend OPS-I05 to what was built*
  - *make log retention, the lease, and the interval Terraform variables*
  - *add `sourceId` to logs, and emit the postings-found metric (OPS-I04)*
  - *have the handler check that the lease outlasts the function's actual timeout*
- *Drop JDM-T13 criterion 4's migration of revision 1 data: nothing was deployed, so there's nothing to migrate.*

#### JDM-I02: Match-work and discovery queues
Status: Accepted. Accepted by: Luke Campbell (2026-12-05), Ryan Fusco (2026-12-05, build-and-operation and database co-owner) and Graham Cohick (2026-12-05, build-and-operation and database co-owner; JDM-I02 producer), per the conditional acceptance recorded in Ryan’s review of PR #52.
Producers: Matcher for new and backlog matches; API for JDM-I05 regeneration commands. Consumer: Matcher. Build-and-operation owns queue wiring.
Route by the authoritative Work type after validating the reference. Until JDM-T08/T09 handle regeneration, acknowledge a valid regeneration reference only after confirming its durable command under that user. Leave the command pending for DB-AP16 recovery. Unknown types and malformed references remain individual failures.
Match queue contract: Each UTF-8 JSON message contains exactly `{"schemaVersion":1,"sub":"<student>","workId":"<work>"}`. The durable Work row supplies the posting, reason and generation. Duplicate references are safe. Reject malformed messages and unknown versions as individual SQS batch failures; bounded redelivery ends in the DLQ. Operators redrive after fixing the cause. Discovery has a separate SQS queue (JDM-014). EventBridge Scheduler sends the fixed UTF-8 JSON body `{"schemaVersion":1,"sourceId":"jobicy.engineering"}`; the scraper Lambda consumes it, checkpoints progress, and sends the same body to that queue for a continuation. No match work reference or requestId is required on discovery messages.

#### JDM-I03: Render request
Status: Accepted
Consumers: delivery
Contract: `schemaVersion:1`, `sub`, `postingKey`, `docId`, `requestId`, `generation`, `reason` (`new_match` or `regenerate`), `rankedExperiences:[{roleId,score,rankedBullets:[{bulletId,score}]}]`, `rankedProjects:[{projectId,score,rankedBullets:[{bulletId,score}]}]`, `skills:[{category,score,rankedSkills:[skillId]}]`. Optional `rankedSectionBullets: [{bulletId, score}]` carries existing bullets directly under a ranked section (DEL-Q17). An omitted or empty list contributes no candidates. Validate IDs against the same docId, require a section parent, and apply the same score, uniqueness and tie-breaking rules as entry bullets. Delivery considers them under their original section heading. Scores use JDM-005. Education and allowed unranked sections come from EB-I03. No rewritten text. Serialize at most 200 KiB (an application limit); oversized output fails visibly. Same work retry sends byte-equivalent stored payload. Delivery uses generation and request ID for conditional ownership and deduplication, preserves old PDFs, and suppresses regeneration email. Producer and delivery consumer agree this payload; shared DB schema approval remains separate.
Accepted by: Ryan Fusco (2026-11-18, consumer: delivery, recorded as DEL-017). Accepted by: Luke Campbell (2026-11-18, provider).

#### JDM-I04: Shared Bedrock budget reservation
Status: Accepted (provider and parser consumer; shared storage/provisioning approval remains separate)
Consumers: experience-bank, Matcher; database and build-and-operation
Contract: `reserve(sub, attemptId, upperBoundMicroUsd, nowUtc)` returns `reserved`, `already_reserved` (not permission to invoke again), `deferred(nextAttemptAt)`, or `blocked_configuration`. Transaction writes one unique reservation and increments three counters only if all caps permit it. Counter window identifiers are UTC and unambiguous (`HOUR#...`, `DAY#...`). Retry of the transaction with the same attempt cannot double charge; a new actual invocation needs a new attempt ID. Counters/reservations remain at least seven days beyond the window. Crash/timeout after reserving may waste allowance but never release uncertain spend. Caller logs actual tokens and estimated cost separately without logging bank/job content. See JDM-006 and DB-I04.
Accepted by: Ryan Fusco (2026-11-18, consumer: experience-bank, recorded as EB-017). Accepted by: Luke Campbell (2026-11-18, provider). Shared database and build-and-operation parts follow DB-I04 and OPS-I05.

#### JDM-I05: Regeneration command intake
Status: Accepted (base intake; WEB-Q08 clarification settled in JDM-011, 2026-11-23)
Consumers: web-app-and-api (command producer), JDM dispatcher/Matcher; experience-bank (status provider), database
Contract:
- Reuse USER#{sub}/WORK#{workId}; workType distinguishes upload_regenerate, per_match_regenerate and existing new_match work. API gets sub from the authenticated token. Store requestId, requestedAt, reason=regenerate, state, and targetDocId or postingKey as applicable. JDM owns state transitions after creation.
- Upload workId is regen-upload:{docId}; targetDocId is fixed. Write conditionally only for regenerate=true. The dispatcher reads the package’s per-upload status and current bank. Only successful parsed/parsed-with-unclassified targetDocId equal to the current bank may fan out. Failed or superseded uploads finish without regenerating; an upload never completed expires as failed upload_not_completed after 24 hours. No inference from a previous bank’s success. Ryan must expose per-upload status keyed by sub/docId through EB-I03; no direct DOC# reads.
- Fanout selects active/unexpired/unapplied matches under JDM-007. Child work IDs derive deterministically from parent requestId and postingKey; store a continuation cursor so retries cannot lose later pages. Recheck targetDocId before each child starts; if replaced again, skip that old command. Regeneration never creates a new digest mark or email.
- Per-match requests require an Idempotency-Key (UUID), used as requestId under the authenticated sub and postingKey. Atomically create work and claim the match’s activeRegenerationRequestId. Repeating the same key for the same match returns the same 202/requestId; another key while active returns 409; a key reused with a different target returns 409. Missing/invalid key returns 400. Ownership failure returns 404. This HTTP addition needs Graham’s agreement.
- After commit, best-effort enqueue JDM-I02 {sub,workId}; persisted pending work is the source of truth if enqueue fails. Generation is allocated atomically when the operation is admitted; retries reuse it. Clear an active request only with a conditional requestId/generation check on terminal completion/failure. Pending render handoff must not release it prematurely.
Accepted by: Luke Campbell (2026-11-18, JDM side), Ryan Fusco (2026-11-19, upload-status provider: `upload_status(sub, docId)` in EB-019). Graham Cohick (2026-11-19, command producer: web-app-and-api, including the `Idempotency-Key` header; his API's side is WEB-013). All parties accepted the base intake and the WEB-Q08/JDM-011 clarification (Ryan Fusco, 2026-11-23). The DB regeneration amendment remains Proposed.

### Consumes

- EB-I03 bank package: use `get_bank`, never read bank items directly. Luke accepts this consumer contract (JDM-008). EB-I02/term dictionaries are deferred in v1; provider/other-consumer signoff on EB-I03 remains separate.
- DB-I01 table conventions, DB-I03 delivery fields and DB-I04 discovery/work/cost schema. JDM proposes replacing LSI1 with a matches-by-date GSI; existing shared conventions remain pending agreement.
- OPS-I01 to OPS-I04 deployment, storage, permissions and metrics; proposed amended intake OPS-I05.
- API-owned settings, authenticated commands and upload-completion/regeneration signal: JDM-Q01 asks Graham for the producer contract. Use existing WEB-T07 and WEB-T10; JDM-I05 is the proposed regeneration intake.

## Open Questions

- **JDM-Q07 (Resolved 2026-12-07): Agree the Jobicy production contract amendments.** Owners: Luke, Graham (API), Ryan (delivery), and all database/operations owners. Resolved by `DB-I04 amendment B revision 2` (Accepted by all three owners in PR `#6`), `DB-I04` amendments C and D (Accepted), `JDM-T11` and `JDM-T12` Done (`#98`), `OPS-I05` amendment B (Accepted), and the `OPS-Q07` JDM row acceptance (`#98`).
  - Uses source ID `jobicy.engineering`, posting key `jobicy.{id}`, one shared engineering feed with user title/location/experience preferences applied locally. Preserves provider/attribution and Jobicy listing URL in snapshots and delivery (`DEL-025`).
  - Persists baseline state, cursor traversal and discovered IDs; creates durable matching work before enqueue. Production does not use the local SQLite harness; `WEB-015` / `JDM-I01 amendment A` replaces private Greenhouse-board entry in this version.
  - Never marks missing feed IDs closed or expires active jobs simply because seven days elapsed; readers enforce `availability=advertised` and `expiresAt > now` (`DB-I04 amendment B revision 2`).
  - Hourly scheduled fresh passes, bounded page work with continuation, and cursor-expiry restart. No 7,363-board schedule. Uses 30-day rolling TTL retention independently of discovery history.
  - Preserves existing budget, experience-bank, generation, and renderer contracts.


### Jobicy change requests (2026-12-01, Resolved)

Historical 2026-12-01 amendment requests under `JDM-Q07`, preserved for auditability. Cross-owner acceptance was subsequently recorded in `JDM-015`, `DB-I04 amendment B revision 2` (PR `#6`), `DB-I04` amendments C and D, `DB-I05 amendment A`, `JDM-I01 amendment A` (`WEB-015`), `DEL-025`/`DEL-028`, `OPS-I05 amendment B`, and `JDM-T11`/`JDM-T12` (`#98`).

Branch scope: `services/scraper/` implements Jobicy discovery cleanly (`#98`); `feature/JDM-T01-greenhouse-local` preserves the earlier local Greenhouse work separately from `main`.

| Request | Owner / reviewer | Existing contract affected | Concrete requested change | Blocks / status |
|---|---|---|---|---|
| JDM-Q08 | Graham (web/API) | JDM-I01, JDM-009, WEB-T07 and source/settings screens | Review one shared `jobicy.engineering` feed replacing the deployed Greenhouse board catalog/private-board flow; agree enrollment, user filters and fresh-user baseline behavior. | **Resolved (2026-12-02):** `JDM-I01 amendment A` / `WEB-015` & `DB-I05 amendment A` Accepted (`#51`, `#41`, `WEB-T07`) |
| JDM-Q09 | Ryan, Graham, Luke (database) | DB-I04 amendment B; DB-T02/T03 | Review the checkpoint/posting/pending-index schema and availability/retention semantics. | **Resolved (2026-12-02 / 2026-12-07):** `DB-I04 amendment B revision 2` Accepted in PR `#6`; amendments C & D Accepted (`#42`–`#45`, `#51`, `#82`) |
| JDM-Q10 | Ryan, Graham, Luke (operations) | OPS-I01/I05, OPS-005/T06/T11, infra/envs/dev and shared CI | Review hourly Scheduler -> SQS -> container worker, existing-table composition, OIDC and separate dev state/manual rollout. | **Resolved (2026-12-06 / 2026-12-07):** `OPS-I05 amendment B` Accepted; deployed on `froop-dev` (`JDM-T12` Done in `#98`) |
| JDM-Q11 | Ryan (delivery) | JDM-I03, DEL-I01, posting snapshots and email links | Confirm `jobicy.{id}` compatibility and retain Jobicy attribution/listing link in snapshots and messages. | **Resolved (2026-12-06 / 2026-12-07):** `DEL-025` & `DEL-028` Accepted; `WEB-T17` merged (`#85`); snapshot attribution implemented in `JDM-T07` (`#105`) |
| JDM-Q12 | All three owners | Shared Summary/Goals/Demo; SYS-Q04 | Agree remote-only, delayed, seven-day discovery coverage and a Jobicy-based demo. | **Resolved (2026-12-02):** Accepted by all three owners below and reconciled in `JDM-013`, `SYS-Q04`, and RFC |

**JDM-Q08 - API, settings and enrollment.** Graham: the deployed source proposal
changes from many `gh.{boardToken}` or private sources to `jobicy.engineering`.
Do not accept arbitrary board URLs for this feed. Please decide whether the existing
subscription endpoint attaches a user to that fixed source or enrollment does so
automatically, and update WEB-T07/UI and its diagram accordingly. Existing settings
still filter each user's jobs downstream; the engineering feed is not proof of a
SWE/entry-level/location match. Current defaults are `titleIncludes=["intern"]`
and daily email; Luke's requested experience is SWE alerts. Please explicitly
review the default title filter and instant-versus-digest choice rather than
silently changing DB-I05. The implemented first *global* pass is quiet. Whether a
newly enrolled user gets existing feed jobs is not implemented and needs agreement.
No source UI, enrollment, matching consumer or default-setting change has shipped.

*Graham Cohick's answer (2026-12-02), recorded at his instruction. His area's side is WEB-015 in `web-app-and-api/architecture.md`.*
- *Enrollment: a student subscribes through the existing endpoint. `jobicy.engineering` is listed as one catalog source by `GET /sources`, and `POST` or `DELETE /subscriptions/jobicy.engineering` attaches or detaches the student. No automatic enrollment, so a student who hasn't opted in costs no matching.*
- *Private boards and manual refresh aren't built in this version: `POST /sources`, `DELETE /sources/{sourceId}`, and `POST /sources/{sourceId}/refresh`. The API accepts no board URL for this feed.*
- *Default title filter: change it from `["intern"]` to `["intern", "junior", "entry", "new grad", "graduate"]`. This keeps Froop aimed at students and bounds matching cost on a feed with few internships. It amends DB-I05, so it is proposed there as DB-I05 amendment A and needs every owner.*
- *Default delivery mode: stays `daily`. He was not asked to change it, and SES is still in the sandbox (OPS-008).*
- *A newly subscribed student: match the feed's last 7 days, limited to the newest 25 postings that pass the student's filters. Show them in the dashboard and the next digest, never as a burst of instant emails. This is Luke Campbell's to accept and build.*
- *Still needed from Luke Campbell: amend JDM-I01 for the fixed feed, so WEB-T07 and WEB-T13 have a contract to build against.*

Luke's response (2026-12-02): accept WEB-015's opt-in model and newest-25
filtered onboarding, as specified in JDM-015 / JDM-I01 amendment A. Publication-time
ordering and META health fields are accepted (DB-I04 amendment B revision 2);
delivery backfill routing confirmed (2026-12-06, DEL-028). Luke accepts the
default-title amendment at DB-I05 amendment A.
*Ryan Fusco (2026-12-06): backfill routing is answered above (dashboard and next digest, no instant burst, Settings unchanged; DEL-028). Publication-time ordering was accepted by him on 2026-12-02 (DB-I04 amendment B revision 2).*

**JDM-Q09 (Resolved 2026-12-02 / 2026-12-07) - Shared schema and recovery.** Superseded by accepted `DB-I04 amendment B revision 2` (accepted by Graham Cohick in PR `#6`, Ryan Fusco, and Luke Campbell) and `DB-I04` amendments C and D. Historical review text below: All owners: review DB-I04 amendment B
against `libs/froop_keys` and `services/scraper/dynamo_discovery.py`. It adds
`SOURCE#jobicy.engineering` / `DISCOVERY` separately from Source META; keeps
`POSTING#jobicy.{id}` / META; uses string jobPostId, sourceId, attribution and
availability=advertised; and indexes pending discoveries as
`DISCOVERY#jobicy.engineering#PENDING` in GSI1. There is no boardToken or inferred
active/expiry state. Existing readers that require active/expiresAt therefore need
an explicit provider-aware amendment before use. Seven-day feed absence must not
close a posting. Decide status-check freshness and retention before matching
stored jobs; unbounded dedup/pending history is an acknowledged current limitation.
The future consumer must paginate, reread base state, persist per-user work, then
acknowledge/remove the index. This consumer is not implemented. Please review the
additive key helper and Moto coverage rather than treating DB-T02/T03 as complete.

*Graham Cohick's review (2026-12-02), as a co-owner of `database`: not accepted yet. He read DB-I04 amendment B, `libs/froop_keys/__init__.py`, and `services/scraper/dynamo_discovery.py`. The feed and text unit tests pass locally (17 ran); the DynamoDB tests were not run, because `boto3` isn't installed on his machine. Three gaps block acceptance:*
1. *No Source record for the feed. Nothing writes `SOURCE#jobicy.engineering` / `META` with the GSI1 `CATALOG` keys (DB-I04). `GET /sources` reads that index, and a subscribe request checks that record, so WEB-015 has no source to list or validate against. Suggested: the seed step writes one Source META item for the feed. `lastSuccessAt` is on the `DISCOVERY` item and `lastErrorCode` is never written, so say which item the API reads them from, and add that read to the API's permissions.*
2. *No way to query recent postings. Only postings found after the first pass get a GSI1 key, and that key is removed once they're handled. The first-matches rule in his JDM-Q08 answer (the last 7 days, newest 25) has nothing to query. Suggested: give every Jobicy posting a GSI1 key such as `SOURCE#jobicy.engineering#POSTINGS` / `{publishedAt}#{postingKey}`, with `publishedAt` stored as ISO 8601 so it sorts.*
3. *Postings never expire. They have no `expiresAt`, though DB-I01 gives postings a 30-day TTL, and no `active` flag, though DB-I04 readers check both. The table grows without limit, and the regeneration window (DEL-014, "posting still active") would treat every Jobicy posting as gone. Suggested: set `expiresAt` to 30 days after `lastSeenAt` on every sighting, and state in the amendment that `availability=advertised` plus an unexpired `expiresAt` is what "active" means for this provider.*

*Smaller points: `location` is stored raw while `title` and `company` go through `plain_text`; `firstSeenAt` and `lastSeenAt` are epoch numbers while DB-I05 uses ISO 8601, so the amendment should say which the table uses; and `libs/froop_keys` holds only the Jobicy keys, so DB-T02 isn't done by it.*

*Added when this was rebased on Ryan Fusco's answer below (2026-12-02): his conditions 1 and 2 and follow-ups 5 and 7 cover gaps 1 to 3 above, with a better design for gap 2 (a separate pending item, so the Posting's GSI1 key can list recent postings). Graham Cohick has not yet said whether he accepts amendment B on those conditions.*

*Ryan Fusco's answer (2026-12-02), as a database co-owner. He accepts DB-I04 amendment B once conditions 1 to 3 are made. Items 4 to 8 are follow-ups that can come with the Matcher (JDM-T02/T03). He reviewed `libs/froop_keys`, `services/scraper/dynamo_discovery.py`, and its tests; all 32 scraper tests pass. The core write path is sound: a whole page is checked before anything is written, writes are fenced transactions, the checkpoint advances only after the writes, a replayed page only updates `lastSeenAt`, and IAM is limited to the feed's keys.*
- *Condition 1: pending work is its own item, not a GSI1 marker on the Posting. A Posting has only one GSI1 key. The base DB-I04 uses it to list a source's postings, and Graham Cohick's first-matches rule for new subscribers (JDM-Q08: last 7 days, newest 25) needs that listing.*
  - *Pending work: `PK=SOURCE#jobicy.engineering`, `SK=PENDING#{postingKey}`, `itemType=PendingDiscovery`, written in the same transaction as the new Posting. The Matcher queries `begins_with(SK, "PENDING#")` and deletes each item only after it has saved the per-user work. A replay still creates nothing for a posting that already exists.*
  - *Posting GSI1: `GSI1PK=SOURCE#jobicy.engineering#POSTINGS`, `GSI1SK={firstSeenAt}#{postingKey}`, so the Matcher can read the newest postings of the last 7 days.*
  - *Pending items have no TTL, like other pending work (DB-I04).*
- *Condition 2: postings get retention. Set `expiresAt = lastSeenAt + 30 days` (epoch seconds, the table's TTL attribute) when the posting is written and whenever `lastSeenAt` is refreshed. A job stays in the feed for at most 7 days, so it can't expire while it's listed. This is data retention, not a claim that the job closed, so "absence isn't closure" still holds. Matches keep their own copy (DB-Q05).*
- *Condition 3: write down the Matcher's rule in place of `active`. A Jobicy posting can be matched when it has a pending item, or when it falls in the new-subscriber window, and only while `expiresAt` is in the future. Readers never infer `active` for this provider.*
- *Follow-up 4: the match copy (`postingSnapshot`) carries `attribution` alongside the apply URL (JDM-Q11).*
- *Follow-up 5: seed the `SOURCE#jobicy.engineering` / `META` record (OPS-T10 runbook or a conditional put by the worker), with `provider=jobicy`, `visibility=catalog`, and `displayName`, so `GET /sources` can list it (WEB-015). Say which item the API reads for "last checked": `lastSuccessAt` on the `DISCOVERY` item, or a copy on META.*
- *Follow-up 6: refresh `lastSeenAt` (and `expiresAt`) at most once a day per posting, not on every hourly pass. Today every pass rewrites about 250 postings in transactions. Cost is roughly $1 a month at an assumed ~5 KB per item (not measured); a daily refresh makes it negligible.*
- *Follow-up 7: store `publishedAt` as ISO 8601 UTC, so it sorts and compares reliably.*
- *Follow-up 8: tests create GSI1 and query the pending items. Record in DB-T02 that `libs/froop_keys` is its package, with the Jobicy builders kept.*
- *Waiting for: Graham Cohick (database co-owner), and Luke Campbell to make conditions 1 to 3.*

**JDM-Q10 - Operations and deployment.** All owners: review the exact module and
runbook in `infra/README.md`. The implementation uses one hourly tick at minute 17
UTC, SQS retry/DLQ and continuation messages, a 120s/256MB container worker,
180s fenced lease, reserved/event-source concurrency 2, batch size 1, 720s queue
visibility, five receives, 14-day logs and failure/DLQ alarms. No VPC, browser,
Bedrock or SES call is in this slice. It consumes the existing table, ECR repo,
SNS topic, boundary and backend bucket; it does not bootstrap them. Please agree
how `froop/dev/discovery.tfstate` is composed/migrated into the eventual shared
environment to avoid double ownership. The manual protected-environment workflow
is a rollout proposal, not a replacement for OPS-005's automatic main deployment.
OIDC subject uses environment `froop-dev`, requiring main-only environment rules;
review permissions/CODEOWNERS, account quota, bootstrap and the default-disabled
schedule before enabling. Review runtime polling/write/log costs; no AWS savings
or live deployment result has been measured. Container build and cloud smoke test
remain prerequisites. Please update OPS-I05/intake, workflow plan and diagram.

*Graham Cohick's review (2026-12-02), as a co-owner of `build-and-operation`: not accepted yet. He read `infra/modules/ingestion/`, `infra/envs/dev/`, `.github/workflows/discovery.yml`, and the scraper's Dockerfile. What's there follows the shared decisions: one image by digest (OPS-004), 14-day logs and no VPC (OPS-015), OIDC with no stored keys (OPS-005), IAM limited to the Jobicy keys, a DLQ alarm (OPS-I04), and the schedule off by default. Three changes are needed before any deploy:*
1. *One state layout, agreed with Ryan Fusco. `infra/envs/dev/` is now the discovery worker's own root, with state key `froop/dev/discovery.tfstate`, and it reads the table through a data source. OPS-T03 plans that same folder as the root for the whole environment. If both are applied, two states own overlapping resources. Suggested: keep one root and one state key for dev, and have it call the `ingestion` module next to the others once OPS-T02 to OPS-T04 exist. Nothing is deployed yet, so this costs nothing to change now.*
2. *Drop `reserved_concurrent_executions = 2`. OPS-T11 criterion 7 already notes that new accounts often start with a Lambda concurrency limit of 10, which rejects reserved concurrency. The event source mapping's `maximum_concurrency = 2` already caps the worker.*
3. *Protect the `froop-dev` GitHub environment. The deploy job runs on a manual trigger from `main`, so anyone with write access can deploy into Ryan Fusco's AWS account (OPS-Q12). Suggested: the environment requires his approval, recorded in OPS-T13.*

*Also: `discovery.yml` is the only workflow in the repository and runs only when its paths change, so pull requests that touch other code run no checks until OPS-T06's `ci.yml` exists. And the project is still in Phase 1 in `planning/AGENTS.md`, with this code merged by its author without review; an early start should be recorded in the phase table (OPS-016).*

*Added when this was rebased on Ryan Fusco's answer below (2026-12-02): his conditions 1 and 2 are the same as changes 1 and 2 above. He describes the `froop-dev` environment as already protected, so change 3 may already be met; Luke Campbell can confirm. Graham Cohick has not yet said whether he accepts the rollout on Ryan Fusco's conditions.*

*Ryan Fusco's answer (2026-12-02), as an operations co-owner. He accepts the ingestion module and `discovery.yml` as an interim rollout once conditions 1 to 3 are made. Items 4 to 7 are follow-ups before the schedule is turned on. What's sound: IAM is scoped per role and by key, the deploy runs by hand from `main` only, through the protected `froop-dev` environment with an immutable image digest, the DLQ and errors have alarms, and the schedule ships disabled. Runtime cost is close to zero: about 720 invocations a month is inside Lambda's free tier, and there's no VPC, Bedrock, or SES.*
- *Condition 1: one dev state key. `infra/envs/dev` is the shared dev environment (OPS-T03), but `discovery.yml` applies it with its own key, `froop/dev/discovery.tfstate`. When `deploy.yml` applies the same folder under another key, two state files would claim the same resources. Use the single dev key OPS-T03 will use (for example `froop/dev/terraform.tfstate`) before the first apply, and OPS-T03 adds to the same `main.tf`.*
- *Condition 2: remove `reserved_concurrent_executions = 2`. New accounts often have a concurrency limit of 10 (OPS-T11 criterion 7), and Lambda won't reserve concurrency when that would leave less than its minimum unreserved pool, so the apply would fail in Ryan's account. The event source's `maximum_concurrency = 2` and the lease already cap the worker.*
- *Condition 3: record the manual deploy as a temporary exception to OPS-I01 (Accepted: pushes to `main` deploy dev automatically). `discovery.yml` stays until OPS-T06 builds `ci.yml` and `deploy.yml`. Then its checks move into `ci.yml`, and its deploy job is deleted.*
- *Follow-up 4: amend OPS-I05 to what was built: no dispatcher for this feed, an hourly schedule at minute 17, and a 120-second scraper timeout (OPS-I05 says 60).*
- *Follow-up 5: make settings Terraform variables: log retention (`log_retention_days`, OPS-015), the lease, and the interval.*
- *Follow-up 6: logs include `sourceId`, and `postingKey` for new postings, and the worker emits the "postings found" EMF metric (OPS-I04).*
- *Follow-up 7: the handler checks that the lease outlasts the function's actual timeout (from `context` at start), not just that it's at least 180 seconds. Otherwise a later timeout increase would let two workers run at once.*
- *Nothing can be deployed until OPS-T02, OPS-T04, and OPS-T11 create the table, ECR repository, SNS topic, permissions boundary, state bucket, and OIDC role in Ryan's account (OPS-Q12). That's an ordering fact, not a defect.*
- *Graham accepts the conditional interim rollout in person as reported by Luke Campbell (2026-12-03). Luke owns conditions 1 to 3. Account-owner approval is required for deployment.*
- *Accepted by: Graham Cohick (2026-12-06), on Ryan Fusco's conditions 1 to 3 and follow-ups 4 to 7.*

**JDM-Q10 decision (2026-12-06, Luke Campbell).** Use the single dev state key `froop/dev/terraform.tfstate`, the event-source concurrency limit of two, and the protected manual discovery workflow as an interim exception. When OPS-T06 takes over, remove the separate deploy job so only one workflow applies that state. Keep the schedule disabled until the account owner approves rollout. This settles the design; deployed permissions and environment protection still need operational verification.

**OPS-Q14 decision (2026-12-06, Luke Campbell, ingestion owner).** Accept the optional render queue input in #59 until JDM-T10 publishes `render_queue_arn`, `render_dead_letter_queue_name` and `render_queue_visibility_timeout_seconds`. Use one renderer timeout setting at the dev root for both modules. Size visibility to at least six times that timeout. This avoids a circular dependency between the modules and keeps the queue in sync when the timeout changes.

Luke's response to Q09/Q10 (2026-12-02): see JDM-015, DB-I04 amendment B
revision 2, and the OPS review addendum. These select one contract while explicitly
preserving the remaining Graham/Ryan confirmations. Code changes come afterward.

**JDM-Q11 - Delivery compatibility.** Ryan: Jobicy posting identities are
`jobicy.{numericId}`; keep the existing requestId/generation, bank-ID and render
payload rules. Free applyUrl is a Jobicy listing page, not the employer ATS link.
Please confirm the snapshot/email/UI link contract carries that URL plus source
attribution, and check any validators that assume `gh.` or boardToken. Preserve
existing at-most-once email behavior; no provider change promises reliable instant
employer-post alerts. Update delivery's interface/task/diagram only after review.
This branch does not alter rendering, notification handoff or SES retry policy.

*Ryan Fusco's answer (2026-12-02), for delivery. It takes effect when JDM-Q12 is agreed.*
- *Posting keys: `jobicy.{numericId}` works with delivery as is. It uses only letters, digits, and `.`, so it's safe in S3 keys, CloudFront signed URLs, and `/matches/{postingKey}` (DEL-Q15). Delivery treats `postingKey` as opaque and checks only that it matches `[A-Za-z0-9._-]{1,200}`. Nothing in delivery parses a `gh.` prefix or a board token, and no delivery task is built yet, so there's nothing to migrate.*
- *JDM-I03 doesn't change. `requestId`, `generation`, the bank IDs, and the 200 KiB limit work as before, and so do delivery's deduplication and at-most-once email (DEL-017, DEL-021).*
- *The match keeps a copy of the posting (DB-Q05). For Jobicy that copy must also hold `attribution`, the provider's name, alongside `applyUrl`. The Matcher copies both from the Posting item when it creates the match (DB-AP07). Delivery reads them only from the match, never from the Posting, because the posting may be gone by the time a digest is sent.*
- *Emails: in instant emails (DEL-T05) and digests (DEL-T06), the apply link is labeled "View on Jobicy" and links to the Jobicy listing page, with the line "Listing from Jobicy." The job description is still never included. If `attribution` is missing, the email uses "View listing" and leaves out the line, rather than failing to send.*
- *No new delivery guarantee: an email is still sent at most once, and how fresh a match is depends on the feed's delay.*
- *Still needed from Luke Campbell: add `attribution` to the match copy in DB-I04 amendment B (the Matcher writes it). Delivery's task criteria change once JDM-Q12 is agreed; nothing changes in DEL-I01.*

**JDM-Q12 - Coverage and demo.** All owners: the instructor's 2026-11-24 advice
(MQ-2026-11-19-02) says short-lived EC2/Playwright is a valid way to add postings;
it does not mandate it or establish approval for this alternative. Luke's current
implementation uses the Jobicy API to reduce per-company collection. Please
confirm that remote-only coverage, publication delay, the seven-day window and
quiet initial baseline meet the course/demo goals. Proposed demo: seed a baseline,
introduce a controlled new provider ID, retry without duplicates, and eventually
show user filtering -> selected resume content -> PDF/email. The real feed cannot
guarantee a fresh matching job during a live demo. AWS credit/account choices and
possible cross-account Bedrock (OPS-Q13) remain separate from this no-Bedrock
collector. Shared scope acceptance and browser/EC2 expansion are not implied.

*Graham Cohick agrees (2026-12-02) to Jobicy as the deployed job source for this version, with its remote-only coverage, publication delay, seven-day window, and quiet first pass, and to a Jobicy-based demo. This drops student-added private boards from this version, so the shared Goal 2 and Demo wording agreed in SYS-Q04 has to change. JDM-001 is still marked Accepted next to JDM-013 and should be marked superseded for the deployed provider. Waiting for: Ryan Fusco.*

*Ryan Fusco agrees (2026-12-02), with the conditions below. With Graham Cohick's agreement, every owner now agrees to the scope. JDM-Q12 is resolved once Luke Campbell makes the changes listed under "Still needed".*
- *Scope: Jobicy's engineering feed is the deployed job source for this version. Its remote-only coverage, publication delay, seven-day window, and quiet first pass are acceptable with about two weeks left. DB-I05 amendment A's wider title filter makes up for the feed's few internships.*
- *No EC2 or Playwright in this version. The instructor called it valid (MQ-2026-11-19-02), but it adds a new service, a running cost, and setup time. It goes in the revised RFC's Alternatives Considered as future work for coverage beyond remote jobs.*
- *Goals, replacing the SYS-Q04 wording:*
  - *Goal 1: seeing the same Jobicy job again, whether from a retried page, overlapping pages, or the next hourly pass, never creates a duplicate posting, match, or email.*
  - *Goal 2: a student who subscribes to the Jobicy feed gets matches only for postings that pass their filters.*
- *Demo, still a recorded video:*
  - *Step 2: subscribe to the feed, and show that the first pass is quiet.*
  - *Step 3: add one controlled posting ID, show it matched once, then repeat the same page and show no duplicate.*
  - *Step 5, replacing the invalid board: a failed page, either malformed or timed out, leaves the checkpoint where it was. The failure alarm fires, and the next pass resumes from there.*
  - *The controlled posting is written by a dev-only script through the same persistence code (`dynamo_discovery.py`). It's never a code path in the deployed worker.*
- *This agreement covers scope and the demo only. It doesn't accept DB-I04 amendment B (JDM-Q09) or the deployment design (JDM-Q10); those are reviewed separately.*
- *Still needed from Luke Campbell:*
  - *mark JDM-001 superseded by JDM-013 for the deployed provider*
  - *move JDM-013 from "Accepted for Luke's scope" to Accepted, citing this agreement*
  - *update SYS-Q04 and the revised RFC's Summary, Goals, and Demo Plan with the wording above*

**Scope close-out (2026-12-02):** JDM-Q12's scope/demo agreement is reconciled
in JDM-013, SYS-Q04 and the revised RFC. Database and operations adoption are still
pending separately. Luke accepts Ryan's attribution-in-snapshot requirement.

**Luke's reconciliation (2026-11-21):** JDM-Q01 has producer agreement; WEB-Q08 has Luke's answer in JDM-011 and waits on Ryan *(Ryan Fusco, 2026-12-06: no longer waiting; he accepted JDM-I05 and the WEB-Q08 clarification, EB-I03, 2026-11-19 to 2026-11-23)*. JDM-Q02 has its design answers and provider task IDs now exist (EB-T01/T02; DEL-T04 to DEL-T07). JDM-Q03: Luke accepts DB-I04 base and OPS-I05; regeneration amendments and OPS-I01 to I04 provider approval remain separate. JDM-Q04 is answered by JDM-012: retain safeguards and review on November 30.


- **JDM-Q01 (Resolved):** Answered by `JDM-009`, `DB-I05` (Accepted 2026-11-19), `JDM-I01`, `JDM-I05`, and `WEB-013` (`WEB-T07` and `WEB-T10` merged). Historical intake text below:
  - Graham: agree JDM-I01, settings (`titleIncludes`, `titleExcludes`, `locationIncludes`, `deliveryMode`), and durable regeneration command producer contract. Upload regeneration must wait for successful bank replacement; per-match commands must authorize `sub` and use an idempotent request ID. Blocks JDM-T03/T07/T09; API task IDs now exist: WEB-T07 and WEB-T10.
  - **Luke’s answers (2026-11-18 restoration):** WEB-Q04/06 are answered by JDM-009; DB-I05 has Luke’s acceptance; WEB-Q03 has a concrete proposed contract in JDM-010/I05, awaiting Graham/Ryan.
  - **Graham Cohick's final answer (2026-11-19):** he accepts JDM-I01 with the JDM-009 IDs, and JDM-I05 as the command producer (WEB-013). The settings are Accepted in DB-I05. Nothing in JDM-Q01 still waits on him, apart from WEB-Q08.
  - **Graham Cohick's answers so far (2026-11-18):** the four settings, their limits, and their defaults are proposed in DB-I05. The endpoints are decided in WEB-001. Still open on his side: JDM-I01 (waiting on source ID format, WEB-Q04) and the regeneration producer contract (WEB-Q03).
- **JDM-Q02 (Resolved):** Answered by `JDM-I03` (Accepted), `JDM-I04` (`#28` parser + `#50` Matcher), `EB-I03` (Accepted), `DEL-017`/`DEL-018`/`DEL-020`, and provider tasks `EB-T01`–`T07`, `DEL-T04`–`T07`. Historical question text below:
  - Ryan: agree JDM-I03 generation/deduplication contract, EB-I02/03 usage, and JDM-I04 parser cost reservations. Confirm how SES send/record failures are reconciled: an SQS/digest conditional write alone cannot guarantee exactly-once external email. Blocks JDM-T06/T08/T09 and full duplicate-email demo signoff. Provider implementation task IDs do not exist yet.
  - **Ryan Fusco's answers (2026-11-18):**
    - JDM-I03 accepted, including `requestId` and `generation` (DEL-017).
    - Resume keys use the generation (DEL-009).
    - JDM-I04 accepted for the parser (EB-017).
    - Emails are sent **at most once** (DEL-018).
    - The term resolver (EB-I02, EB-007) is deferred, so the Matcher doesn't depend on it in v1.
    - Separately, Ryan recommends a URL-safe `postingKey` separator (DEL-Q15).
    - Digest index keys are now supplied by DEL-020; Luke agrees under JDM-007. Shared DB approval remains pending.
  - **Luke’s answer (2026-11-18):** JDM-I03/I04 and DEL-Q13/15 resolved by JDM-006/007/008. EB-I03 accepted as consumer; EB-I02 deferred. JDM-Q02 no longer waits for Luke’s design answer. Provider implementation task IDs and overall EB/DB contract signoff remain outstanding.
- **JDM-Q03 (Resolved):** Answered by `DB-I04` base (Accepted 2026-11-21) and `OPS-I05` (Accepted 2026-11-21; amendments Accepted 2026-12-06); DB/OPS task IDs (`DB-T01`–`T03`, `OPS-T01`–`T13`) exist and are implemented/merged.
- **JDM-Q04 (Resolved):** Answered by `JDM-012` (review date 2026-11-30; safeguards retained through `#50`, `#72`, and `#82`). Original risk note: *Is there a simpler fallback if time runs short?*
  - **The concern:** the project is due in about a month. This design includes:
    - an 8-state work machine
    - leases with fencing generations
    - checkpointed table scans
    - a reservation ledger

    Most JDM tasks are blocked on cross-area agreements.
  - **Possible fallbacks** (Luke's call), if a checkpoint the group picks (for example, the end of November) arrives with JDM-T02 and JDM-T04 unfinished:
    - Drop the scan checkpoints. A small Greenhouse catalog fits in one DynamoDB scan page.
    - Use SQS visibility timeouts plus conditional status changes instead of leases and fencing. Keep only the match `generation` (DEL-017).
    - Cut the work states down to about four: pending, deferred, done, and failed.
  - Owner: Luke Campbell
  - Status: Resolved by JDM-012
- **SYS-Q04 (defined in architecture/AGENTS.md):** all three owners now agree; shared RFC wording updated in this restoration.

### Planning exit check (2026-11-18)
- Scope and review drafted; frozen baseline preserved.
- `JDM-001` (superseded for deployed feed by Accepted `JDM-013`), `JDM-005`–`JDM-010`, `JDM-I01`, `JDM-I03`–`I05`, and `DB-I04 amendment A` are Accepted. (Historical 2026-11-18 note: JDM-010/I05 regeneration intake and shared approvals were Proposed before their 2026-11-21/2026-12-06 acceptances.)
- Interfaces drafted on provider side with requests to consumers; shared acceptances outstanding.
- Ordered implementation plan exists; blocked tasks name unresolved contracts.
- Current diagram includes proposals with dashed borders.
- Area stays Draft until cross-area contracts are agreed; no phase change or application code is part of this work.

### Planning update (2026-11-21)
JDM-I01 and the base JDM-010/I05 intake now have all named acceptances. JDM-011 remains a cross-area clarification; DB-I02 has the expiry concern DB-Q10. Phase 1 and area Draft remain unchanged.

## Requests From Other Areas

Update 2026-11-18: recommended answers now appear in JDM-003 to JDM-007, DB-I04 and OPS-I05. Answered Luke-owned pointers were removed on 2026-11-18; outstanding requests below still need action. Luke’s SYS-Q01/02/03 confirmations are recorded at source; other owners’ approval remains separate.

Pointers to items defined in other areas that this area's owner has to act on. Answer each one where it's defined, then delete its row (see "Coordinating Across Areas" in `planning/architecture/AGENTS.md`).

| ID | Defined in | What's needed |
|---|---|---|
| DB-Q11 | `database/architecture.md` | Resolved by DB-Q11 (2026-12-06). JDM-T07 writes the three immutable snapshot display fields at match creation; GSI3 projects them for the feed. |
| WEB-015 | `web-app-and-api/architecture.md` | Resolved (2026-12-02): JDM-I01 amendment A sets the one fixed `jobicy.engineering` feed and newest-25 filtered onboarding (Accepted by Luke Campbell and Graham Cohick). |
| DB-I05 amendment A | `database/architecture.md` | Resolved (2026-12-02): Luke Campbell accepted the updated default title filter (`intern`, `junior`, `entry`, `new grad`, `graduate`). |
| DB-I04 amendment A, send-marker extension | `database/architecture.md` | Luke Campbell accepted on 2026-12-06. JDM-T09 parks an early upload until its target document is current; clear the send marker under the lease when returning it to pending for dispatch. A superseded document must never trigger fan-out. |
| OPS-T11, OPS-T12 | `build-and-operation/implementation-plan.md` | Resolved 2026-12-06. Luke Campbell, Ryan Fusco and Graham Cohick accepted the AWS account setup and teardown plans. |
| MQ-2026-11-19-02 | `questions/2026-11-19-instructor-meeting.md` | Luke Campbell: the instructor said Playwright is valid on a short-lived EC2 instance set up with Ansible. Decide whether to change JDM-001 (Greenhouse JSON only) (2026-11-24). |
| Repository `AGENTS.md` | `AGENTS.md` at the repository root | Luke Campbell: check the Code Map rows for this area's folders, and add a Phase 2 block to this area's `AGENTS.md` like the ones in the other areas (added 2026-11-23). |
| EB-I03 return shapes | `experience-bank/architecture.md` | Resolved 2026-12-06: Luke confirmed the ExperienceBank class and EB-I03 return shapes for Matcher. |
| DEL-Q17 | `delivery/architecture.md` | Luke Campbell accepted Ryan's optional field on 2026-12-06: students' original section bullets can participate in tailoring even when their template has no role headings. See DEL-Q17. |


**Review requests from JDM-T02 (#52)**

| Owner | Requested decision |
|---|---|
| Ryan Fusco | Review current_doc_id(sub) as EB-I03 provider and the proposed OPS-I05 scheduled recovery invocation as operations coordinator. |
