# Database Architecture

Source: RFC 0001 (`architecture/inputs/Froop_inital_architecture.pdf`), Data Model, pp.4–5, and the DynamoDB column of the diagram (p.3). The interfaces DB-I01 to DB-I05 are Accepted by all three owners (see each one's status below). Anything still labelled `Proposed` is not yet agreed. This is a shared area. For each item type, the owner of the area that writes it should be the one who proposes it.

## Scope

**Owns:**
- The logical design of the single DynamoDB table: the access patterns it serves, the key formats (`PK`, `SK`), GSI1, GSI2, GSI3, and the TTL attribute.
- The registry of item types: which area writes each one and which areas read it.
- The attribute definitions of every item type, proposed by the area that writes it.
- Conditional-write rules that enforce uniqueness, such as one posting per postingKey and one match per user and posting.

**Does not own:**
- Provisioning the table in each environment, and its Terraform: `build-and-operation` (OPS-I02).
- S3 key layouts: the area that writes each prefix (EB-I01, DEL-I01).
- The code that reads and writes items: each area.
- What the data means to the product, such as what makes a bullet valid or when a match is created. Those rules belong to the area that owns the concept.

## Current Design Diagram

![Database: current design](architecture.png)

Source: `architecture.drawio`. The diagram shows the design **as it stands now**:
- **Solid borders:** the initial architecture or Accepted decisions.
- **Dashed borders:** Proposed or pending items.
- **Grey boxes:** parts that belong to other areas.

Keep it in step with this file (see "Keeping Area Diagrams Current" in `planning/architecture/AGENTS.md`).

## Initial Architecture

> **Frozen baseline.** This is RFC 0001 *as originally submitted* (`architecture/inputs/Froop_inital_architecture.pdf`), transcribed without changes. It is never updated when decisions change the design. The current design is in **Decisions** below, and the whole current system is in `architecture/revised-rfc/`.

- **AWS Services, DynamoDB (p.4):** "Database to store our info". Why: "Access patterns are well defined and key based; serverless; and works with un/semistructured data"
- **Data Model (p.4):** "All app data, from user profiles to job matches, lives in DynamoDB. S3 holds uploaded files and generated resume PDFs."
- **Access patterns (p.4–5):**
  - "Get or update a user's profile and settings"
  - "Save, list, or delete a user's experience bank"
  - "Add a posting only if it's new"
  - "Find users subscribed to a source, then filter by their settings"
  - "Create a match once per user and posting; list a user's matches, newest first"
  - "Manage a user's private sources and subscriptions"
  - "List catalog sources; find matches waiting for a digest; cap Bedrock spend per hour"
- **Table design, single table (p.5):**
  - "Partition key: USER#{cognito sub}, SOURCE#{id}, POSTING#{postingKey}, or COST#{hour}"
  - "Sort key: PROFILE, SETTINGS, DOC#... (uploads, roles, bullets, skills), SUB#{sourceId}, MATCH#{postingKey}, or META"
  - "postingKey: a hash of normalized company, title, and location, so the same job from two sources gets one key. Conditional puts block duplicate postings and matches."
  - "Postings store title, company, location, full description, apply link, and the sources that listed them. Postings expire 30 days after last seen."
  - GSIs: "GSI1: a source's subscribers, and all catalog sources"; "GSI2: matches waiting for a digest"; "LSI1: matches by created date"
- **Security (p.7):** "All user data in DynamoDB and S3 is stored under that ID, so users can only see their own data."
- **Diagram, DynamoDB column (p.3):** "DynamoDB (single table): users · settings, sources · subscriptions, postings (TTL 30 d), experience bank, matches, hourly cost counters"

## Architecture Review

_None yet._

## Decisions

### DB-001: The table uses on-demand capacity
Accepted by: Ryan Fusco (2026-11-19), Graham Cohick (2026-11-19), Luke Campbell (2026-11-21).
**Luke's reasoning:** On-demand fits intermittent discovery, upload and digest traffic without an initial capacity-tuning task. It does not impose a hard spending limit.
Status: Accepted (2026-11-21)
Date: 2026-11-19
Context: Answers DB-Q04. Traffic comes in bursts (scrapes, digests, uploads) and the table is idle most of the day (RFC p.3).
Decision: The table and its three GSIs use DynamoDB on-demand capacity in every environment.
Alternatives:
- Provisioned capacity with auto scaling. Rejected: it needs capacity planning, and it charges for idle capacity, which the budget can't afford (OPS-009).
Consequences:
- There's no capacity to tune before Phase 5. Load Planning can revisit this if a load target needs it.
- Cost scales with requests, so it's covered by the monthly budget alert (OPS-009).

## Access Patterns

Every way the data is read or written. They come from the RFC (pp.4–5) and the decisions since. Rows follow their defining contracts; the regeneration amendment (DB-I04 amendment A) is Accepted (2026-12-06). Nothing goes into the table design unless a row here needs it.

| ID | Access pattern | Needed by | Served by | Source |
|---|---|---|---|---|
| DB-AP01 | Get or update a user's profile and settings | web-app-and-api | `USER#{sub}` / `PROFILE`, `SETTINGS` | RFC p.4 |
| DB-AP02 | Get a user's current bank: resolve the current-upload pointer, then read that upload's items | experience-bank (through its package, EB-010) | `USER#{sub}` / `DOC#…` | RFC p.5, EB-008 |
| DB-AP03 | Replace a user's bank: write the new upload's items, switch the pointer, delete the old items | experience-bank | `USER#{sub}` / `DOC#…` | EB-002, EB-008 |
| DB-AP04 | Add a posting only if it's new | job-discovery-and-matching | `POSTING#{postingKey}` / `META`, conditional put | RFC p.5 |
| DB-AP05 | Find the users subscribed to a source, then filter by their settings | job-discovery-and-matching | GSI1 `SOURCE#{sourceId}#SUBSCRIBERS` (DB-I04) | RFC p.5 |
| DB-AP06 | List catalog sources | job-discovery-and-matching | GSI1 `CATALOG` (DB-I04) | RFC p.5 |
| DB-AP07 | Create a match once per user and posting, with a copy of the posting details | job-discovery-and-matching | `USER#{sub}` / `MATCH#{postingKey}`, conditional put | RFC p.5, DB-Q05 |
| DB-AP08 | List a user's matches, newest first | web-app-and-api | GSI3 `USER#{sub}#MATCHES`, sorted by `createdAt` (DB-Q02, DB-I04) | RFC p.5 |
| DB-AP09 | Manage a user's subscriptions *(private sources removed for Jobicy, WEB-015)* | web-app-and-api writes; job-discovery-and-matching reads (DB-I04) | `USER#{sub}` / `SUB#{sourceId}` | RFC p.5, WEB-015 |
| DB-AP10 | Find matches waiting for a digest | delivery (the Notifier) | GSI2 `DIGEST#{mode}#{window}`. The Matcher sets the mark (DEL-011, DEL-020). | RFC p.5, DEL-011, DEL-020 |
| DB-AP11 | Update a match's delivery state, conditionally | delivery | `USER#{sub}` / `MATCH#{postingKey}` | DB-I03 |
| DB-AP12 | *Superseded by DB-AP17.* Check, and add to, the cost caps: per-user hourly, platform hourly, and platform daily | experience-bank, job-discovery-and-matching | `COST#{hour}`, `COST#{day}`, `USER#{sub}` / `COST#{hour}` (DB-Q07) | RFC p.5, OPS-002, OPS-010 |
| DB-AP13 | Find a user's matches in the regeneration window: posting still active, not marked applied | job-discovery-and-matching | `USER#{sub}` / `MATCH#…`, filtered on `appliedAt`, then a check that the posting exists | DEL-014 |
| DB-AP14 | Mark a match as applied, or unmark it | web-app-and-api | `USER#{sub}` / `MATCH#{postingKey}` (DB-Q06) | DEL-014 |
| DB-AP15 | *Superseded for Jobicy (2026-12-02): no dispatcher; one fixed feed (JDM-014).* Enumerate due/enabled sources | dispatcher | Paginated filtered scan, DB-I04 | JDM-003 |
| DB-AP16 | Recover due work and expired leases | dispatcher/Matcher | Paginated filtered scan, DB-I04 | JDM-004 |
| DB-AP17 | Reserve budget once across three counters | parser/Matcher | Transaction + reservation ID, DB-I04 | JDM-006 |
| DB-AP18 | *Superseded by DB-AP25 (2026-12-02).* Persist dispatcher continuation/lease | dispatcher | SYSTEM#JDM / DISPATCH#{passType} | JDM-003 |
| DB-AP19 | *Superseded for Jobicy (2026-12-02): no private sources (WEB-015).* List a user's private sources | web-app-and-api | GSI1 `USER#{sub}#SOURCES` (DB-I04) | RFC p.5, DB-I04 |
| DB-AP20 | *Superseded by DB-AP23 (2026-12-02): feed absence isn't closure (JDM-013).* List a board's postings, to reconcile after a complete poll | job-discovery-and-matching | GSI1 `BOARD#{boardToken}#POSTINGS` (DB-I04) | JDM-002, DB-I04 |
| DB-AP21 | Admit a regeneration request: request key, work item, and the match's active request, in one transaction | web-app-and-api (per match), job-discovery-and-matching (fan-out children) | `USER#{sub}` / `REGENREQ#…`, `WORK#…`, `MATCH#…` (DB-I04 amendment A) | JDM-I05, WEB-013 |
| DB-AP22 | Save and resume an upload regeneration's fan-out position | job-discovery-and-matching | `USER#{sub}` / `WORK#regen-upload:{docId}`, `fanoutCursor` (DB-I04 amendment A) | JDM-I05 |
| DB-AP23 | List a source's recent postings, newest published first, for a new subscriber's first matches | job-discovery-and-matching | GSI1 `SOURCE#{sourceId}#POSTINGS` / `{publishedAt}#{postingKey}`, descending | DB-I04 amendment B revision 2, JDM-I01 amendment A |
| DB-AP24 | Query, then acknowledge, pending discoveries | job-discovery-and-matching | `SOURCE#{sourceId}` / `begins_with(SK, "PENDING#")`, paginated | DB-I04 amendment B revision 2 |
| DB-AP25 | Claim, save, and resume the feed's discovery checkpoint | job-discovery-and-matching (scraper) | `SOURCE#{sourceId}` / `DISCOVERY`, fenced conditional updates | DB-I04 amendment B, JDM-014 |
| DB-AP26 | Claim, save, resume, and clear the Matcher recovery sweep's checkpoint | job-discovery-and-matching (Matcher recovery worker, JDM-T10) | `SYSTEM#JDM` / `RECOVERY#{sweep}`, fenced conditional updates | DB-I04 amendment D, OPS-I05 |

## Item Types

The item types listed in RFC p.5. Rows follow their defining contracts; the regeneration amendment (DB-I04 amendment A) is Accepted (2026-12-06). The digest send claim (DEL-027) is Accepted (2026-12-06).

| Item type | `PK` | `SK` | Written by (area) | Read by | Definition |
|---|---|---|---|---|---|
| Profile | `USER#{sub}` | `PROFILE` | web-app-and-api | delivery (email address) | DB-I05 |
| Settings | `USER#{sub}` | `SETTINGS` | web-app-and-api | job-discovery-and-matching, delivery | DB-I05 |
| Experience (`itemType` `Upload`, `Section`, `Entry`, `Bullet`, `SkillCategory`, `Skill`, `UnclassifiedSection`, `HeaderBlock`, `CurrentUpload`; experience-bank may rename them before its first write, and the registry follows) | `USER#{sub}` | `DOC#…` | experience-bank | experience-bank only. Other areas go through its package, EB-I03 (EB-010). | DB-I02 |
| Subscription | `USER#{sub}` | `SUB#{sourceId}` | web-app-and-api (DB-I04, answers DB-Q03) | job-discovery-and-matching, web-app-and-api | DB-Q01 |
| Match | `USER#{sub}` | `MATCH#{postingKey}` | job-discovery-and-matching (including the digest mark, DEL-011), plus delivery state from delivery and the applied flag from web-app-and-api (DB-Q06) | web-app-and-api, delivery | DB-Q01, DB-I03 |
| Source | `SOURCE#{id}` | `META` | catalog seed (catalog sources), web-app-and-api (private sources), job-discovery-and-matching (polling fields only) (DB-I04, answers DB-Q03) | job-discovery-and-matching, web-app-and-api | DB-Q01 |
| Posting | `POSTING#{postingKey}` | `META` | job-discovery-and-matching | delivery, web-app-and-api | DB-Q01 |
| Cost counter (`CostCounter`: platform hourly and daily; per-user hourly as `USER#{sub}` / `COST#HOUR#…`, DB-I04) | `COST#HOUR#{UTC-hour}`, `COST#DAY#{UTC-date}` | `META` | job-discovery-and-matching, experience-bank (EB-017, through JDM-I04) | job-discovery-and-matching, experience-bank | DB-Q01 |
| Work | USER#{sub} | WORK#{workId} | job-discovery-and-matching | JDM workers | DB-I04 |
| *Dispatcher checkpoint (superseded for Jobicy, 2026-12-02: no dispatcher)* | SYSTEM#JDM | DISPATCH#{passType} | job-discovery-and-matching | dispatcher | DB-I04 |
| Discovery checkpoint (`DiscoveryCheckpoint`) | `SOURCE#{sourceId}` | `DISCOVERY` | job-discovery-and-matching (scraper) | scraper | DB-I04 amendment B |
| Pending discovery (`PendingDiscovery`) | `SOURCE#{sourceId}` | `PENDING#{postingKey}` | scraper creates; Matcher checkpoints subscriberCursor and acknowledges | Matcher | DB-I04 amendments B and C |
| Cost reservation | USER#{sub} | COSTRES#{attemptId} | parser/Matcher via JDM-I04 | parser/Matcher | DB-I04 |
| Recovery checkpoint (`RecoveryCheckpoint`) | `SYSTEM#JDM` | `RECOVERY#{sweep}` | job-discovery-and-matching (Matcher recovery worker) | Matcher recovery worker | DB-I04 amendment D (Accepted) |
| Regeneration request key (`RegenerationRequest`) | `USER#{sub}` | `REGENREQ#{requestId}` | web-app-and-api | web-app-and-api | DB-I04 amendment A (Accepted) |
| Digest send claim (`DigestSend`), one per student, mode, and window; expires by TTL | `USER#{sub}` | `DIGESTSEND#{mode}#{window}` | delivery (Notifier) | delivery | DEL-027 (Accepted) |

## Interfaces

### Provides

#### DB-I01: Table conventions
**Luke's reasoning (2026-11-21):** One table and three access-pattern indexes avoid a second store; GSI3 preserves stable match keys while supporting the date-ordered feed.
Status: Accepted (2026-11-21)
Consumers: all areas, build-and-operation (provisions it)
Contract:
- **Table:** a single table with generic key attributes `PK` and `SK`, using the formats in Item Types.
- **GSI1:** four lookups (DB-I04): `CATALOG` → every catalog board (DB-AP06); `USER#{sub}#SOURCES` → a student's private boards (DB-AP19); `SOURCE#{sourceId}#SUBSCRIBERS` → who follows a board (DB-AP05); `BOARD#{boardToken}#POSTINGS` → a board's postings, for reconciliation (DB-AP20).
- **GSI2:** matches waiting for a digest, bucketed by send window: `DIGEST#hourly#{UTC-hour}` or `DIGEST#daily#{UTC-date}`, sorted by `{sub}#{createdAt}#{postingKey}` (DEL-020).
- **GSI3:** a user's matches by creation date: `USER#{sub}#MATCHES` / `{createdAt}#{postingKey}` (DB-I04). It replaces the RFC's LSI1, so the table has no local secondary index (DB-Q02).
- **Capacity:** on-demand (DB-001).
- **TTL:** postings expire 30 days after they were last seen.

Every item carries an item-type attribute. A new item type needs a new row in Item Types before anything writes it.
Accepted by: Ryan Fusco (2026-11-19), Graham Cohick (2026-11-19). Luke Campbell (2026-11-21).

#### DB-I02: Experience items
**Luke's answer (2026-11-21):** Agree bank ownership, verbatim fields, current-version pointer and fixed statuses. Withhold final schema acceptance until DB-Q10 separates upload-link expiry from TTL. Canonical/dictionary fields are deferred with EB-007, not required in v1.
Status: Accepted (2026-11-23). DB-Q10, the one condition Luke Campbell set, is agreed by all three owners in the form he proposed.
Written by: experience-bank
Consumers: experience-bank only. The Matcher, the Renderer, and the API read and delete through the experience bank package (EB-I03, EB-010).
Contract: Item types under `PK=USER#{sub}`, `SK=DOC#…`:
- **Upload record:** `docId`, file name, status (`awaiting_file`, `pending`, `parsed`, `parsed_with_unclassified`, `failed`; `expired` is reported once `uploadExpiresAt` passes with no file), error reason, upload time, `uploadExpiresAt` (the link deadline; not the TTL attribute, DB-Q10), and the student's `regenerate` choice, kept for display only (EB-019, WEB-Q08). Only `.tex` files are accepted (EB-001).
- **Section:** its heading (`source` and `text`), its category (`education`, `experience`, `projects`, `technical_skills`, `awards`, `certifications`, `publications`, `leadership`, or `other`), and its position (EB-016, Accepted by Ryan Fusco, 2026-11-19).
- **Entry (role, education entry, or project):** a stable ID, the entry type, its section, its position, and its heading fields (for example title, organization, and dates), each with `source` and `text` (EB-012).
- **Bullet:** a stable `bulletId`, `source`, `text`, the entry it belongs to, and its position.
- **Skill category:** its name (for example `Languages`) with `source` and `text`, and its position (EB-016, Accepted by Ryan Fusco, 2026-11-19).
- **Skill:** `source`, `text`, its skill category, its position, and a derived `canonical` term with the dictionary version that produced it (EB-007, Deferred by Ryan Fusco, 2026-11-18: not in this version).
- **Unclassified section:** `source` and `text` for a leftover section that hasn't been classified yet, because the cost cap was reached (EB-013).
- **Header block:** `source` and `text` (EB-014).
- **Current-upload pointer:** a per-user item naming the current `docId` (EB-008, Accepted by Ryan Fusco, 2026-11-19).

The exact sort-key formats follow DB-I01. `source` and `text` are never modified after they're written. A new upload replaces the whole set (EB-002). **TTL (DB-Q10):** the current upload's record and its items never carry the TTL attribute `expiresAt`. Only items that are no longer current get it, as the safety net in EB-008.
Accepted by: Ryan Fusco (2026-11-19, writer: experience-bank; re-confirmed with the DB-Q10 change 2026-11-23), Graham Cohick (2026-11-19; the DB-Q10 change 2026-11-23), Luke Campbell (2026-11-21, conditional on DB-Q10, which is now agreed). Canonical/dictionary fields on skills are deferred with EB-007 and not in v1.

#### DB-I03: Match delivery state
**Luke's reasoning (2026-11-21):** Conditional delivery updates protect current generations; S3 history avoids an ever-growing item. Matcher-owned digest marks agree with JDM-007.
Status: Accepted (2026-11-21)
Written by: delivery (on Match items, which job-discovery-and-matching writes). The digest mark is the exception: the Matcher sets it (DEL-011).
Consumers: web-app-and-api (shows the state), job-discovery-and-matching
Contract: Attributes on `USER#{sub}` / `MATCH#{postingKey}`:
- `renderStatus` (pending, rendered, skipped, failed), `renderReason` (for example `bank_replaced`, DEL-003), `renderedAt`
- `pdfKey`: the current resume, `resume/{sub}/{postingKey}/g{generation}.pdf` (DEL-009). Earlier resumes are listed from that S3 folder, not stored on the item (DB-Q08).
- `generation` and `requestId` of the latest render request. Every delivery-state write is conditional on `generation` (DEL-017). *(Who sets `generation` is clarified by DB-I04 amendment A: whoever admits a render request sets it, and delivery only checks it.)*
- `notifyStatus` (pending, sending, sent, failed), `sendingSince`, `sentAt`. Emails are sent at most once (DEL-018).
- the GSI2 keys that mark a match as waiting for a digest (format above, DEL-020). The Matcher writes them when it creates the match (for hourly and daily students). The Notifier removes them after sending, or when the match was skipped or failed, and moves still-pending matches to the next window's bucket (DEL-011, DEL-020).

Writes are conditional updates, so a duplicate SQS message changes nothing.
Accepted by: Graham Cohick (2026-11-18), Ryan Fusco (2026-11-19, writer of the delivery fields). Luke Campbell (2026-11-21).

#### DB-I04: Greenhouse discovery, durable work and budget records
**Luke's acceptance scope (2026-11-21):** Accept the base contract: durable work, paginated recovery, immutable snapshots and transactional cost reservations give retries a recoverable result. The pending regeneration amendment still requires separate shared approval after WEB-Q08. DB-I01/I03 are now Accepted; DB-I02 remains Proposed. *(Later: DB-I02 was Accepted by all three once DB-Q10 was agreed; see DB-I02.)*
Status: Accepted (2026-11-21; regeneration amendment excluded)
Consumers: job-discovery-and-matching, web-app-and-api, delivery, experience-bank, build-and-operation
Contract:
- **Access patterns added:** DB-AP15 list all enabled/due sources; DB-AP16 recover due work/expired leases; DB-AP17 uniquely reserve budget and atomically increment three counters; DB-AP18 checkpoint dispatcher scans. Initial implementation uses paginated filtered scans for AP15/16, with persisted cursors for AP18; do not claim this scales indefinitely.
- **Source:** `PK=SOURCE#{sourceId}, SK=META`; `itemType=Source`, `provider=greenhouse`, `boardToken`, `visibility=catalog|private`, `ownerSub` (private only), `displayName`, `enabled`, `nextPollAt`, `refreshAllowedAt`, `leaseUntil`, `leaseGeneration`, `lastSuccessAt`, `lastErrorCode`, timestamps. Catalog seed writes catalog configuration; API writes private configuration; dispatcher/scraper only update operational fields. Catalog GSI1 keys `CATALOG` / `SOURCE#{sourceId}`; private sources GSI1 keys `USER#{sub}#SOURCES` / `SOURCE#{sourceId}`. Private ownership checked on the base record.
- **Subscription:** `PK=USER#{sub}, SK=SUB#{sourceId}`; `itemType=Subscription`, `sourceId`, `createdAt`; GSI1 keys `SOURCE#{sourceId}#SUBSCRIBERS` / `USER#{sub}`. API writes; Matcher reads and confirms authoritative membership after GSI lookup. Duplicate creation is conditional; deletion is idempotent. JDM-I01 owns validation semantics.
- **Posting:** `PK=POSTING#{postingKey}, SK=META`; `itemType=Posting`, `provider`, `boardToken`, string `jobPostId`, title, company display name from source metadata, location, plain-text description, HTTPS apply URL, `firstSeenAt`, `lastSeenAt`, `providerUpdatedAt` if supplied, `active`, `expiresAt` (epoch seconds). GSI1 keys `BOARD#{boardToken}#POSTINGS` / `POSTING#{postingKey}` enable complete-board reconciliation. No user source membership is stored in this public item. Reader checks active/expiry, independently of TTL.
- **Match core:** existing `USER#{sub}` / `MATCH#{postingKey}`; `itemType=Match`, `postingKey`, immutable `postingSnapshot` (title/company/location/apply URL/plain-text description), top-level `title`, `company`, `location` copied from that snapshot during conditional match creation for the GSI3 feed, `createdAt`, `docId`, `requestId`, `generation`, `deliveryMode`, `rankingVersion` (dictionaryVersion deferred with EB-I02). JDM owns core/ranking fields, delivery owns DB-I03 fields, API owns `appliedAt`. Atomic conditional creation includes digest mark for new hourly/daily matches. Snapshot over 128 KiB UTF-8 fails visibly; serialize every item below an application ceiling of 300 KiB, leaving room for delivery fields. PDF history is listed from the S3 match folder (DEL-009, JDM-008); no pdfHistory array or separate history items (DB-Q08).
- **Work:** `PK=USER#{sub}, SK=WORK#{workId}`; `itemType=Work`, `postingKey`, `sourceId`, `reason`, `requestId`, `generation`, `docId`, `state`, `nextAttemptAt`, `leaseOwner`, `leaseUntil`, `leaseGeneration`, `attemptCount`, `createdAt`, `errorCode`, persisted `renderPayload` (maximum 200 KiB), and `rankingVersion`. States: pending, waiting_bank, deferred_budget, ranking, render_pending, complete, failed, blocked_configuration. Pending work has no TTL; terminal records retained for deduplication while matches remain. Claims/commits check fencing generation; stale workers cannot mutate current match generations. Pending work and match creation are transactionally consistent per JDM-004. Work stores a posting reference before match creation; an expired/closed posting can terminate unmatched work visibly.
- **Dispatcher checkpoint:** `PK=SYSTEM#JDM, SK=DISPATCH#{passType}`; `itemType=DispatchCheckpoint`, serialized `lastEvaluatedKey`, pass start time, lease owner/expiry/generation. Dispatcher updates conditionally; crash resumes or safely restarts the pass.
- **Cost counters:** `PK=COST#HOUR#{UTC-hour}, SK=META`; `PK=COST#DAY#{UTC-date}, SK=META`; per-user `PK=USER#{sub}, SK=COST#HOUR#{UTC-hour}`. `itemType=CostCounter`, integer `reservedMicroUsd`, window start/end, expiry at least seven days after window. Both parser and Matcher use JDM-I04; neither bypasses it.
- **Reservation:** `PK=USER#{sub}, SK=COSTRES#{attemptId}`; `itemType=CostReservation`, upper bound, caller, model/pricing version, window IDs, createdAt, expiry. A single transaction conditionally creates it and increments all three counters within caps. Separate invocations require separate attempt IDs. Unknown outcome consumes reservation conservatively.
- **Matches newest first (DB-Q02):** propose a GSI3 instead of LSI1: `GSI3PK=USER#{sub}#MATCHES`, `GSI3SK={createdAt}#{postingKey}`. Keep the stable match primary key for deduplication. Projection contains keys/basic feed fields; details come from base reads. Feed is eventually consistent; return newly created match directly where immediate visibility is required.
- **Digest index:** preserve DB-I03 ownership, but GSI2 keys and timing are defined by DB-I03/DEL-020 and agreed by Luke under JDM-007; overall shared schema approval remains pending (DB-Q09). *Ryan Fusco's answer (2026-11-18): buckets by send window, with hourly sends at the top of each UTC hour and daily sends at 13:00 UTC (DEL-020, DB-I01, DB-I03).*
Accepted by: Ryan Fusco (2026-11-19; the complexity risk in JDM-Q04 still stands), Graham Cohick (2026-11-19; the pending regeneration amendment below comes back to him separately). Luke Campbell (2026-11-21). DB-I01/I03 are Accepted; DB-I02 remains Proposed pending DB-Q10. *(Later: DB-I02 was Accepted by all three once DB-Q10 was agreed; see DB-I02.)*

#### DB-I04 amendment A: Regeneration commands
Status: Accepted (2026-12-06). Drafted by Ryan Fusco (2026-11-23), from JDM-I05, JDM-011, and WEB-013.
Written by: web-app-and-api (creates commands), job-discovery-and-matching (every later state change)
Consumers: job-discovery-and-matching, web-app-and-api, delivery (reads `generation`)
Contract: adds to DB-I04. Every field DB-I04 already defines is unchanged.
- **Work type.** Work items gain `workType`: `new_match`, `upload_regenerate`, or `per_match_regenerate`. Work written before this amendment is `new_match`.
- **Upload regeneration command** (JDM-I05, JDM-011):
  - `PK=USER#{sub}`, `SK=WORK#regen-upload:{docId}`; `workType=upload_regenerate`, `targetDocId={docId}`, `requestId` (equal to the work ID), `requestedAt`, `reason=regenerate`, `state=pending`, `fanoutCursor` (absent until fan-out starts), plus DB-I04's lease fields.
  - The API creates it with `attribute_not_exists(PK)`, only when `regenerate` is true, before it returns the upload form (WEB-013). A repeat with the same `docId` is a no-op.
  - The dispatcher finds it through the existing recovery scan (DB-AP16). It fans out only when `upload_status(sub, targetDocId)` is `parsed` or `parsed_with_unclassified` and is the current bank.
  - It ends `complete`, or `failed` with `errorCode` `upload_failed`, `upload_expired`, `upload_superseded`, or `upload_not_completed` (the 24-hour fallback, JDM-011).
  - `fanoutCursor` is the serialized position in the DB-AP13 query, saved after each page, so a retry resumes and never skips later matches.
- **Child work, one per match in the window:** `SK=WORK#regen:{parentRequestId}:{postingKey}`; `workType=per_match_regenerate`, `postingKey`, `parentRequestId`, `requestId={parentRequestId}`. Created conditionally, so a repeated page creates nothing new.
- **Per-match command** (`POST /matches/{postingKey}/regenerate`): `SK=WORK#regen:{requestId}:{postingKey}`, where `requestId` is the `Idempotency-Key` UUID; `workType=per_match_regenerate`, `postingKey`, `requestedAt`, `generation`.
- **Request-key item** (new item type): `PK=USER#{sub}`, `SK=REGENREQ#{requestId}`; `itemType=RegenerationRequest`, `postingKey`, `workId`, `createdAt`. It lets the API tell a replay (same key, same match: return the same 202) from a reused key (same key, other match: 409).
- **On the Match item** (JDM-owned fields): `activeRegenerationRequestId` and `activeRegenerationGeneration`.
- **Who sets `generation` (clarifies DB-I03):** whoever admits a render request. The Matcher sets it to 1 when it creates the match; a regeneration's admission (below) raises it by 1. Delivery never changes `generation`. It checks it on every write (DEL-017) and writes `requestId` and the render fields.
- **Admission, one transaction** (DB-AP21), for a per-match command or for each child:
  1. put the request-key item (per-match only), conditional on `attribute_not_exists(SK)`
  2. put the work item, conditional on `attribute_not_exists(SK)`
  3. update the match: set `activeRegenerationRequestId = :rid`, `generation = generation + 1`, `activeRegenerationGeneration` to that new value; conditional on the match existing and `attribute_not_exists(activeRegenerationRequestId)`. **For a per-match command only,** also conditional on `renderStatus <> pending`.

  If step 3 fails because another request is active, the API returns 409 (`regeneration_in_progress`). If it fails because the match's resume is still rendering, the API returns 409 (`render_in_progress`) and the student tries again later. This follows JDM-004: a regeneration doesn't replace a render that's still running.
- **Fan-out children after an upload are admitted even while a render is pending.** That older render was built from the replaced bank, so the Renderer skips it anyway (DEL-003), and the raised `generation` makes it drop the render (DEL-017). If that match was in instant mode, its email is lost; the new resume still appears in the dashboard, and regenerations never send email (DEL-008). If steps 1 and 2 fail because the same key was already used for the same match, the API returns the stored 202 and `requestId`.
- **Release:** job-discovery-and-matching removes `activeRegenerationRequestId` and `activeRegenerationGeneration` when the work reaches a final state, conditional on both still holding this request's values. A pending render handoff doesn't release it.
- **Delivery:** unchanged. The Renderer already drops a render whose `generation` is lower than the match's (DEL-017), so an older render that finishes late loses.
- **Retention:** commands, child work, and request-key items have no TTL while the match exists, like other final work (DB-I04).
- **New access patterns:** DB-AP21 (admit a regeneration request in one transaction) and DB-AP22 (save and resume the fan-out cursor). Finding pending commands reuses DB-AP16, and choosing matches reuses DB-AP13.
Accepted by: Ryan Fusco (2026-11-23), Graham Cohick (2026-11-23), Luke Campbell (2026-12-06, Matcher consumer and database co-owner). Retaining the durable command and generation lets replay preserve the intended match and delivery state.

**Proposed extension (2026-12-06): the send marker on regeneration work.** Proposed by Luke Campbell in the OPS-I05 recovery amendment (PR #72), and written here by Graham Cohick, whose API creates the commands.
- `matchQueueSentAt`, which amendment C defines for `new_match` work, also applies to `upload_regenerate` and `per_match_regenerate` work. It is the epoch second at which SQS accepted the command's JDM-I02 reference.
- Whoever sends the reference (the API after it writes the command, or the Matcher's recovery sender) sets it with one conditional update: only while `state` is `pending`, the marker is absent and `leaseGeneration` matches the send attempt (zero for the initial API send). A command the Matcher has already claimed is left alone.
- A pending command without the marker, including one written before this extension, is eligible for the recovery scan (DB-AP16). JDM-T09 owns that recovery.
- Setting it is best effort. If the update is lost after a successful send, recovery sends the same deterministic work ID once more, and the consumer's conditional claim makes the repeat harmless.
- As for `new_match` work, clear it when returning a command to `pending` for redispatch.

Status: Accepted (2026-12-06). Accepted by: Graham Cohick (2026-12-06, API owner and database co-owner). Accepted by: Luke Campbell (2026-12-06, Matcher consumer). Accepted by: Ryan Fusco (2026-12-06, database co-owner).

#### DB-I04 amendment C: Jobicy Matcher work and enrollment receipts

Status: Accepted. Accepted by: Luke Campbell (2026-12-05), Ryan Fusco (2026-12-05, build-and-operation and database co-owner) and Graham Cohick (2026-12-05, build-and-operation and database co-owner; JDM-I02 producer), per the conditional acceptance recorded in Ryan’s review of PR #52.
For this amendment, workType distinguishes new_match, upload_regenerate, per_match_regenerate and subscription_backfill. The completed receipt has no posting or lease fields. Recovery skips receipts. Regeneration command details remain in amendment A.
Access patterns reuse DB-AP16 for work recovery, DB-AP23 for enrollment selection and DB-AP24 for pending discovery. To record posting_expired before acknowledging a pending posting, emit an OPS-I04 JSON log event with postingKey and sourceId; no per-user Work exists for this outcome.

- PendingDiscovery stores optional subscriberCursor, the last fully committed subscriber-page DynamoDB key. Advance it only after all eligible work for that page is durable.
- Per-posting Work uses workType=new_match and the deterministic new:{postingKey} work ID. matchQueueSentAt is an optional epoch-second SQS acknowledgement. Clear it when returning work to pending for redispatch.
- Enrollment-created new-match work carries discoveryOrigin=subscription_backfill. JDM-T07 stores deliveryMode=daily on a newly created backlog match. Existing work preserves its origin and progress.
- One completed Work receipt per user at backfill:jobicy.engineering has workType=subscription_backfill, subscriptionCreatedAt and ordered postingKeys (up to 25). Commit it with the selected work, checking current membership and settings. Re-enrollment may replace it only under the new membership timestamp; replay returns the original selection. Receipts do not enter the match queue.
- Ranking uses the existing renderPayload (serialized JDM-I03 payload, at most 200 KiB), docId and rankingVersion fields.

#### DB-I04 amendment D: Matcher recovery checkpoint

Status: Accepted (2026-12-07). JDM-T10 uses the fenced checkpoint to resume completed pages after interruption. Deployment also requires the DB-T02 key builder.
Written by: job-discovery-and-matching (the Matcher recovery worker, JDM-T10; JDM-T09 may add its own sweep)
Consumers: job-discovery-and-matching
Contract: adds one item type to DB-I04. Every existing field and key is unchanged.
- **Key:** `PK=SYSTEM#JDM`, `SK=RECOVERY#{sweep}`; `itemType=RecoveryCheckpoint`. `sweep` names one paginated recovery scan (DB-AP16) and matches `[a-z0-9_-]{1,64}`. The JDM-T10 worker uses `matcher`. It's a platform singleton, keyed like the superseded dispatcher checkpoint (`SYSTEM#JDM` / `DISPATCH#…`), because the sweep covers every student's partition and belongs to no source (unlike `SOURCE#{sourceId}` / `DISCOVERY`). The keys come only from `froop_keys.recovery_checkpoint(sweep)`, which returns `PK` and `SK` only: no index keys, so the item never appears in GSI1 to GSI3.
- **Fields:**
  - `lastEvaluatedKey`: the base-table Scan's `LastEvaluatedKey` (a map of string `PK` and `SK`) after the last *completed* page. Absent means the next run starts a new sweep from the beginning.
  - `sweepStartedAt`: epoch seconds when the current sweep began. `lastSweepCompletedAt`: epoch seconds when the last full sweep finished, so operations can measure sweep time (OPS-I05).
  - Fencing: `leaseOwner` (a unique invocation token, such as the Lambda request ID), `leaseUntil` (epoch seconds), and `leaseGeneration` (an integer, raised by 1 on every claim). `updatedAt` (epoch seconds).
- **Claim:** at the start of a run, one conditional update creates the item if it's missing, or takes it over if the lease has expired: condition `attribute_not_exists(PK) OR leaseUntil <= :now`; set `leaseOwner`, `leaseUntil = :now + lease`, `leaseGeneration = if_not_exists(leaseGeneration, 0) + 1`, and `sweepStartedAt` if no cursor is stored. The lease is at least the function timeout (120 seconds, OPS-I05), from configuration (OPS-I01). If the claim fails, another run holds the sweep: this run exits without scanning.
- **Save after each completed page:** set `lastEvaluatedKey` (or, after the final page, remove it and set `lastSweepCompletedAt`), with the condition `leaseOwner = :me AND leaseGeneration = :gen`. A stale run whose lease was taken over fails the condition and stops, so cursors never move backwards or skip a page. A page interrupted before this write is repeated by the next run; recovery actions are already idempotent (conditional claims, deterministic work IDs).
- **Release:** at the end of a run, set `leaseUntil = :now` under the same fence, so the next hourly run doesn't wait for expiry. A lost release only delays the next run until `leaseUntil`.
- **The sweep skips this item.** It lives in the scanned table, and the worker processes only `itemType=Work`. A malformed `lastEvaluatedKey` is logged (no key values) and cleared under the fence, which restarts the sweep rather than stalling it.
- **Retention:** no TTL. One item per sweep, a few hundred bytes.
- **New access pattern:** DB-AP26 (claim, save, resume, and clear the recovery checkpoint). The scan itself stays DB-AP16.

Accepted by: Ryan Fusco (2026-12-07), Graham Cohick (2026-12-07), Luke Campbell (2026-12-07, Matcher owner and database co-owner).

#### DB-I05: Profile and Settings items
Status: Accepted (2026-11-19). Proposed by Graham Cohick, whose area writes both items (answers his part of DB-Q01). Accepted by: Graham Cohick (2026-11-18), Luke Campbell (2026-11-18; JDM-009), Ryan Fusco (2026-11-19).
Written by: web-app-and-api
Consumers: delivery (the email address and delivery mode), job-discovery-and-matching (the filters and delivery mode)
Contract:
- **Profile:** `PK=USER#{sub}`, `SK=PROFILE`; `itemType=Profile`, `sub`, `email`, `createdAt`, `updatedAt`.
  - `email` is the student's verified email address, read from Cognito when the item is created (WEB-003). It isn't updated if the address later changes in Cognito.
- **Settings:** `PK=USER#{sub}`, `SK=SETTINGS`; `itemType=Settings`, `deliveryMode`, `titleIncludes`, `titleExcludes`, `locationIncludes`, `updatedAt`.
  - `deliveryMode`: `instant`, `hourly`, or `daily`. Default: `daily`.
  - `titleIncludes`, `titleExcludes`, `locationIncludes`: lists of strings. Defaults: `titleIncludes` is `["intern"]`, and the other two are empty.
  - **Limits:** each list holds at most 20 terms. Each term is 1 to 60 characters after trimming, and a list has no two terms that differ only by case. The API enforces this (WEB-008), so readers can rely on it.
  - **Meaning:** how the Matcher applies the filters is defined by `job-discovery-and-matching` (JDM-005). This contract only fixes their names, types, and limits.
- **Creation:** the API creates both items together, with a conditional write, the first time a signed-in student calls `GET /me` (WEB-003). A student can't subscribe to a source before then.
- **Updates:** `PUT /me` replaces the whole Settings item. No other area writes either item.
- **A missing Settings item** means the student has never opened the dashboard. Readers do no work for that student, and don't assume defaults.
- **A changed delivery mode** applies to matches created afterwards. A match keeps the `deliveryMode` it was created with (DB-I04).
- **Timestamps** are ISO 8601 in UTC.

Why the default title filter: empty filters mean no restriction (JDM-005), so a new student who subscribes to a large board would otherwise trigger a ranking call for every posting on it. Whether `intern` also matches "Internship" depends on how the Matcher compares terms (WEB-Q06).
Accepted by: Graham Cohick (2026-11-18), Luke Campbell (2026-11-18; JDM-009), Ryan Fusco (2026-11-19).

#### DB-I05 amendment A: Default title filter for the Jobicy feed
Status: Accepted (2026-12-02). Proposed by Graham Cohick (2026-12-02), answering JDM-Q08. Accepted by: Graham Cohick (2026-12-02). Accepted by: Luke Campbell (2026-12-02). Accepted by: Ryan Fusco (2026-12-02).
Contract: changes one default in DB-I05. Everything else in DB-I05 is unchanged.
- **Default `titleIncludes`:** `["intern", "junior", "entry", "new grad", "graduate"]`, in place of `["intern"]`.
- **Why:** deployed discovery is now one feed of remote engineering jobs (JDM-013, Proposed across areas), which lists few internships. With `intern` alone, a new student would see almost no matches. These terms keep the default aimed at students and still limit how many postings reach the ranking call. Matching is by case-insensitive substring (JDM-009), so `entry` also matches "entry-level", and `intern` still matches "Internal".
- **Existing students:** unchanged. The default applies only when Settings are first created (WEB-003).
- **Limits and the other defaults** (delivery mode `daily`, empty `titleExcludes` and `locationIncludes`, 20 terms of up to 60 characters) are unchanged.
- **Depends on JDM-Q12:** if the group keeps Greenhouse instead of Jobicy, this amendment is withdrawn.
Accepted by: Graham Cohick (2026-12-02). Accepted by: Luke Campbell (2026-12-02). Accepted by: Ryan Fusco (2026-12-02): substring matching makes `intern` match "Internal" and `graduate` match "Undergraduate"; on an engineering feed, with terms students can edit, that's acceptable.

**Regeneration amendment (JDM-I05):** drafted below as DB-I04 amendment A (2026-11-23).

### Consumes
- **Provisioning of the table in each environment:** OPS-I02 from `build-and-operation`.

## Open Questions

**Luke’s answers to DB-Q08/09 (2026-11-18):** accept S3-folder PDF history (DEL-009) and next-window digest keys/timing (DEL-020), per JDM-007/008. These no longer wait on Luke; shared DB contracts still need all owners.

Answers at source (2026-11-18; each is now settled by an Accepted DB-I interface, see the Resolved line on each question): DB-Q01 discovery-owned fields above; DB-Q02 GSI3; DB-Q03 API configuration writes/JDM operational writes; DB-Q05 immutable bounded snapshot; DB-Q07 transactional counters and unique reservations (Ryan Fusco agrees, 2026-11-18: EB-017). Ryan Fusco and Graham Cohick have since agreed. New questions: **DB-Q08** (Ryan/Luke): replace unbounded DB-I03 `pdfHistory` with child records before delivery implementation. *Ryan Fusco's answer (2026-11-18): drop `pdfHistory` entirely; history is the S3 folder `resume/{sub}/{postingKey}/` (DEL-009). DB-I03 is updated above, and is now Accepted.* **DB-Q09** (Ryan/Luke): define digest GSI2 keys and timing before JDM-T07. *Ryan Fusco's answer (2026-11-18): DEL-020.* Both blocked final DB-I04 acceptance. *Resolved (2026-12-07): DB-I03 and DB-I04 are Accepted (see their status lines), which settles DB-Q08 and DB-Q09.*

- **DB-Q01: What attributes do the remaining item types have?** That's Profile, Settings, Subscription, Match (apart from the delivery state), Source, Posting, and Cost counter. The owner of the area that writes each type needs to propose them.
  - **Luke’s answer (2026-11-18):** Luke’s discovery-owned attributes are supplied in DB-I04. Profile/Settings remain Graham’s responsibility. Keeping the definitions together avoids competing schemas.
  - *Graham Cohick's answer for Profile and Settings (2026-11-18): DB-I05. Luke Campbell's proposal for the other types is DB-I04.*
  - *Resolved (2026-12-07): DB-I04 and DB-I05 are Accepted by all three owners.*
  - Owner: Graham Cohick (Profile, Settings), Luke Campbell (Subscription, Match, Source, Posting, Cost counter)
  - Blocks: DB-I01 acceptance, delivery's use of postings and settings
- **DB-Q02: LSI1 has to be decided before the first deploy.** *Proposed answer: GSI3 (DB-I04). Luke Campbell proposed it and Ryan Fusco agrees (2026-11-18). Graham Cohick agrees (2026-11-18), so every owner agrees: the table has GSI3 and no local secondary index. DB-I01 and DB-I04, which define GSI3, are now Accepted by all three owners.* A local secondary index can only be created along with the table. It also limits each user's partition to 10 GB, and every user's data lives in one partition. The alternatives are a GSI, or sorting matches by an `SK` that includes the date.
  - **Luke’s answer (2026-11-18):** Agree GSI3 and no LSI1: stable primary keys preserve deduplication, while a separate date index serves the feed. Graham already agreed to GSI3 (2026-11-18); full shared-schema approval remains separate.
  - *Resolved (2026-12-07): GSI3 and no LSI1 are in DB-I01 and DB-I04, both Accepted.*
  - Owner: Ryan Fusco, Luke Campbell
  - Blocks: DB-I01, the first deploy of the `data` module
- **DB-Q03: Who writes Subscription items, and Source items for private pages?** They're created through the API (`POST /subscriptions`, `POST /sources`), but `job-discovery-and-matching` owns the concept. *Proposed answer (Luke Campbell, DB-I04): `web-app-and-api` writes Subscription items and the configuration of private Source items, and `job-discovery-and-matching` updates only a source's polling fields. Graham Cohick agrees (2026-11-18). The attribute definitions are in DB-I04, now Accepted.*
  - **Luke’s answer (2026-11-18):** API writes user source configuration and subscriptions; catalog seed writes catalog configuration; JDM writes poll state, postings and matches. The authenticated API already owns user commands, so another writer service is unnecessary. Graham already agreed to this write split (2026-11-18); the complete DB-I04 schema is now Accepted.
  - *Resolved (2026-12-07): settled by DB-I04 (Accepted by all three owners).*
  - Owner: Graham Cohick, Luke Campbell
  - Blocks: Item Types
- **DB-Q04: Which capacity mode should the table use?** *Answered by Ryan Fusco (2026-11-19): on-demand (DB-001, Accepted 2026-11-21).*
  - *Resolved (2026-12-07): DB-001 and DB-I01 are Accepted.* Recommendation: on-demand. Traffic comes in bursts and is idle most of the day (RFC p.3), and on-demand needs no capacity planning before Phase 5.
  - Owner: Ryan Fusco
  - Blocks: DB-I01
- **DB-Q05: Matches need their own copy of the posting details.** Postings expire 30 days after last seen, but matches and resumes never expire (DEL-007). A match has to stay viewable, and able to be re-ranked (DEL-014), after its posting is gone. Recommendation: when the Matcher creates a match, it copies the posting's title, company, location, apply link, and description onto the match item. That copy is never updated.
  - **Luke’s answer (2026-11-18):** Agree immutable title/company/location/apply-link/description snapshot with the DB-I04 size bound. Historical matches and regeneration must work after posting expiry.
  - *Resolved (2026-12-07): the immutable snapshot is in DB-I04 (Accepted).*
  - Owner: Luke Campbell (writes Match items), Ryan Fusco
  - Blocks: DEL-004 emails, the dashboard's match view, DEL-008
- **DB-Q06: Where does the "applied" flag on a match live?** Regeneration skips matches the student has applied to (DEL-014). Recommendation: an `appliedAt` attribute on the match, set and cleared by `web-app-and-api` from the dashboard. *Graham Cohick accepts the recommendation (2026-11-18): `web-app-and-api` writes `appliedAt` (DB-AP14). **Ryan Fusco confirms (2026-11-19).** Resolved: both owners agree.*
  - Owner: Graham Cohick, Ryan Fusco
  - Blocks: DEL-014

- **DB-Q07: Per-user and daily cost counters.** OPS-002 and OPS-010 cap Bedrock spend at $1 per hour per user, $5 per hour for the platform, and $1.50 per day for the platform. The RFC only has one `COST#{hour}` counter. Recommendation:
  - **Luke’s answer (2026-11-18):** Agree one transactional reservation across hourly user, hourly platform and daily platform counters using JDM-I04; both parser and Matcher use it. This prevents independent callers from overspending.
  - Keep `PK=COST#{hour}, SK=META` as the hourly platform total.
  - Add `PK=COST#{day}, SK=META` as the daily platform total.
  - Add `PK=USER#{sub}, SK=COST#{hour}` for each user.
  - Give each a TTL a few days out.
  - Callers update all three in one transaction, conditioned on none exceeding its cap.
  - *Resolved (2026-12-07): the transactional counters and reservations are in DB-I04 (Accepted).*
  - Owner: Luke Campbell (writes the cost counters), Ryan Fusco
  - Blocks: OPS-002, OPS-010, EB-017

- **DB-Q10: Separate upload-link expiry from item deletion.** *Resolved 2026-11-23.* Owner: Ryan Fusco (bank writer), Graham Cohick and Luke Campbell (shared schema). Blocked: final DB-I02 acceptance and DB-T02/T03.
  - **Luke's proposed answer (2026-11-21):** Persist the 15-minute deadline as uploadExpiresAt; keep the public create_upload response's expiresAt field unchanged. Reserve the table TTL attribute expiresAt for intentional record deletion. Current upload metadata and its current-bank items have no TTL; link expiry alone must never delete them. Apply retention/cleanup only when an item is no longer current, under the bank cleanup policy.
  - **Ryan Fusco agrees (2026-11-23).** EB-019 is amended to match, and DB-I02 above now uses `uploadExpiresAt`.
  - **Graham Cohick agrees (2026-11-23).** Resolved: all three owners agree.
  - Reasoning: DB-T01 selects expiresAt as the table TTL attribute, while EB-019/DB-I02 reuse that name for the link deadline. [DynamoDB TTL documentation](https://docs.aws.amazon.com/amazondynamodb/latest/developerguide/time-to-live-ttl-how-to.html) specifies one attribute name for deletion eligibility. Luke agrees to the proposed separation; Ryan and Graham must confirm it before the shared schema is changed.
- **DB-Q11 (resolved): Project the posting title, company and location in the matches index.** Raised by Graham Cohick (2026-12-03) while reviewing DB-T01 (PR #12). GSI3 projects `createdAt`, `renderStatus`, `notifyStatus`, `appliedAt`, `generation`, and `pdfKey` (`infra/modules/data/table.json`). The matches feed, `GET /matches` (WEB-I01, DB-AP08), also returns each match's `title`, `company`, and `location`. Those live inside `postingSnapshot`, and an index can project only top-level attributes, so the feed can't get them from GSI3. Two options:
  1. **Top-level copies.** The Matcher also writes `title`, `company`, and `location` as top-level attributes when it creates a match, and GSI3 projects them. One index query serves a page of the feed.
  2. **Base-table read.** The API queries GSI3 for a page, then reads those matches from the base table (one `BatchGetItem` of up to 100 keys) for the three fields. No schema change, but a second request for every page, and it reads whole match items, snapshots included.
  - **Decision: option 1. Accepted by: Luke Campbell (2026-12-06)**, as recommended by Graham and Ryan. JDM-T07 copies the fields during match creation; WEB-T08 reads the projected fields. Existing environments must review GSI replacement before applying this schema.
  - **Graham Cohick's recommendation:** option 1. It adds three small strings to each match and keeps the feed to one query. Changing a GSI's projection later means deleting and recreating the index, so it's cheapest to settle before OPS-T04 first deploys the table. If it isn't settled by then, WEB-T08 uses option 2.
  - **Ryan Fusco's recommendation (2026-12-06; Luke Campbell accepted option 1 on 2026-12-06, see the decision above): option 1, as Graham Cohick recommends.** Reasons:
    - The match item holds the whole posting inside `postingSnapshot`, including a plain-text description that can be up to 128 KiB (the snapshot limit above). Option 2 reads those whole items back for every page of the feed just to show three short strings, and DynamoDB charges reads by item size.
    - The three copies are small and never drift, because the snapshot is immutable: the Matcher writes `title`, `company`, and `location` once, in the same conditional transaction that creates the match (DB-I04 "Match core"). Delivery still reads the snapshot for emails, so nothing else changes.
    - A GSI's projection can't be changed in place. Nothing is deployed yet (OPS-T04 hasn't applied the table), so changing `infra/modules/data/table.json` now costs nothing, and later it means recreating the index.
    - What it takes, once Luke Campbell accepts: (a) add `title`, `company`, and `location` to GSI3's `NonKeyAttributes` in `table.json` (DB-T01 criterion 5 and its test); (b) add the three attributes to the "Match core" list in DB-I04, as top-level copies of the snapshot values; (c) the Matcher (JDM-T06, `services/matcher/`) writes them, with a test that they equal the snapshot's; (d) WEB-T08 reads them from GSI3. Only these three are copied; the apply URL and attribution stay in the snapshot, because the feed doesn't show them.
    - If it isn't settled before the table is first deployed, WEB-T08 uses option 2, as Graham Cohick noted.
  - Owner: Luke Campbell (writes Match items), Ryan Fusco (coordinator; `table.json`)
  - Implementation: DB-T01 projects the fields, JDM-T07 writes the immutable values, and WEB-T08 uses projected values when present and reads the snapshot for older matches.

### DB-I04 amendment B: Jobicy discovery (JDM-Q07 / JDM-T12)
Status: Superseded by revision 2 below, which is in force. (Historical revision 1 context;
Luke authorized initial implementation on 2026-11-29 before shared revision 2 was agreed.)
- Access patterns: claim/resume one feed, idempotently persist provider IDs, query
  pending discoveries for later per-user fan-out. Existing PK/SK/GSI1 conventions
  are reused; no new table/index is required.
- Checkpoint: `SOURCE#jobicy.engineering` / `DISCOVERY`, itemType
  `DiscoveryCheckpoint`. Fields: `leaseOwner` (unique invocation token), epoch
  `leaseUntil`, `cursor` (string/null), bounded `cursorHashes`, `startedAt`,
  `running`, `baselineComplete`, `nextPollAt`, `lastSuccessAt`. The Source META
  record remains untouched. Token + expiry fence every mutation/transaction.
- Posting: `POSTING#jobicy.{id}` / `META`, itemType Posting, provider jobicy,
  string jobPostId, postingKey, sourceId, title, company, location, description,
  applyUrl, attribution, publishedAt, epoch firstSeenAt/lastSeenAt,
  availability=advertised, discoveryStatus=baseline|pending (future complete).
  No boardToken, active/expiry inference, or TTL. Consumer migration must explicitly
  handle this provider's lifecycle instead of Greenhouse closure/expiry rules.
- Pending index only on new IDs after baseline: GSI1PK
  `DISCOVERY#jobicy.engineering#PENDING`, GSI1SK `POSTING#{postingKey}`.
  Future fan-out must query with pagination, confirm base state, persist all
  per-user work before acknowledging/removing the sparse index. That consumer
  is not part of T12. Replayed discovery only updates lastSeenAt on existing rows.
- Entire page validated before writes. Chunks of <=10 postings + checkpoint fence
  transact below 4 MiB, each serialized posting <=300 KiB. Checkpoint advances
  after all chunks. Partial writes replay safely; baseline remains quiet until
  the first complete traversal. No automatic retention/reset migration.
Implementation: libs/froop_keys, services/scraper/dynamo_discovery.py.

Review by Graham Cohick (2026-12-02): not accepted yet. Three gaps: no Source META record for the feed, no index for querying recent postings, and no `expiresAt` or `active` on postings. The detail is in his reply under JDM-Q09 in `job-discovery-and-matching/architecture.md`, next to Ryan Fusco's answer, whose conditions cover the same gaps. Waiting for: Luke Campbell to amend.

Luke response (2026-12-02): the proposed revision below addresses these gaps; final shared acceptance and implementation remain pending.

Revision 1 above is historical implementation context; the proposed revision below supersedes its pending-index layout only after shared acceptance.

### DB-I04 amendment B: Jobicy discovery, revision 2 (2026-12-02)
Status: Accepted by Luke Campbell, Ryan Fusco (with the implementation conditions below), and Graham Cohick (2026-12-02, PR #6). Revision 1 above is superseded.
Implementation note: PRs `#43` and `#44` implemented revision 2 cleanly (`PendingDiscovery`, Source `META` seeding/health, `publishedAt` GSI1 indexing, and 30-day rolling TTL) and deployed it to `froop-dev`.

- **Access patterns:** list the fixed catalog source; read its health; query all
  recent source postings; query/acknowledge pending discoveries; claim/resume the
  fixed feed. Reuse the existing table/GSI1; no new table/index.
- **Source:** PK=SOURCE#jobicy.engineering, SK=META, itemType=Source, provider=jobicy,
  visibility=catalog, displayName="Jobicy engineering", enabled=true;
  GSI1PK=CATALOG, GSI1SK=SOURCE#jobicy.engineering. Seed conditionally and never
  overwrite configuration during polls. The worker copies lastSuccessAt on a
  completed traversal and a bounded lastErrorCode on failure; clear the error on
  success. The API reads META only for source health, not private cursor/lease data.
- **Checkpoint:** retain SOURCE#jobicy.engineering / DISCOVERY and existing cursor,
  baseline, time bucket and fencing fields. Source health updates and the relevant
  completion checkpoint must be transactionally consistent. Preserve the quiet
  global baseline and cursor-expiry restart without erasing posting identities.
- **Posting:** POSTING#jobicy.{id} / META, itemType=Posting, provider=jobicy,
  sourceId, string jobPostId, title, company, plain-text location/description,
  HTTPS applyUrl, attribution, publishedAt, firstSeenAt, lastSeenAt, expiresAt,
  availability=advertised. publishedAt is canonical UTC YYYY-MM-DDTHH:mm:ssZ;
  firstSeenAt/lastSeenAt/expiresAt are integer epoch seconds (explicitly different
  from ISO Profile/Settings timestamps). Preserve firstSeenAt and publishedAt on
  replay; do not silently truncate content.
- **Recent postings:** GSI1PK=SOURCE#jobicy.engineering#POSTINGS,
  GSI1SK={publishedAt}#{postingKey} on EVERY posting, including the baseline.
  Query descending with a seven-day publication cutoff, paginate, confirm base
  eligibility and apply user filters before stopping at 25 matches. firstSeenAt
  records ingestion time, not publication/newest ordering.
- **Pending item:** SOURCE#jobicy.engineering / PENDING#{postingKey},
  itemType=PendingDiscovery, postingKey, createdAt (epoch), no TTL. Create this
  item in the SAME fenced transaction as each first-seen post after baseline;
  never create it for baseline posts or recreate it on replay. Query the source
  partition with begins_with(SK,"PENDING#"); paginate. This replaces revision 1's
  sparse pending GSI1 marker. Recompute transaction chunk bounds for paired items.
- **Retention:** expiresAt=lastSeenAt+30 days on initial insertion and refresh.
  Refresh recorded lastSeenAt/expiry at most once per UTC day per posting to reduce
  hourly writes; it denotes last persisted sighting, not every network observation.
  DynamoDB TTL is eventual: readers enforce expiresAt even while the row remains.
- **Eligibility:** matching requires unexpired advertised data plus either pending
  work or the subscriber's publication window. Do not require/infer active for
  Jobicy. Feed absence does not close a job; eligibility is not verified employer
  availability. A future status reconciliation can explicitly mark closed jobs.
- **Acknowledgement:** create all durable per-user work before deleting a pending
  item. If its Posting expired/disappeared, record a terminal posting_expired result
  and acknowledge without ranking/email; never recreate the Posting from pending
  state. Matches retain immutable snapshots independent of source-row TTL.
- **Snapshot:** include attribution and applyUrl for delivery; preserve all existing
  DB-Q05 limits, requestId/generation and no rewritten resume text.
- **Tests before merge:** real GSI1 in Moto; baseline/recent-window ordering; paired
  posting/pending transaction rollback and retry; pending pagination/ack; daily
  refresh and expiry-before-TTL-deletion; source health and existing fence tests.
  DB-T02 remains broader work; keep its Jobicy builders in libs/froop_keys.

*Ryan Fusco's answer to revision 2 (2026-12-02): accepts it, with the conditions below. It meets his JDM-Q09 conditions 1 to 3 and follow-ups 4, 6, and 8.*
- *`publishedAt` ordering: accepted. Ordering by first sighting would make an old job imported late look new, and `publishedAt` is never rewritten on replay, so the index key is stable. Conditions:*
  - *Write the parsing rule down and test it: Jobicy's `pubDate` is read as UTC unless it carries an offset, then normalized to `YYYY-MM-DDTHH:mm:ssZ`.*
  - *A posting whose `pubDate` can't be parsed doesn't fail its page, because a whole-page failure would repeat every hour until the message reaches the dead-letter queue. Store it with `publishedAt` set from `firstSeenAt`, mark it `publishedAtSource=firstSeen`, and log a warning (no posting content in the log).*
- *Source META: the worker creates it with a conditional put if it's missing, then only ever updates its health fields (`lastSuccessAt`, `lastErrorCode`). No manual seed step is needed.*
- *Pending items, retention, daily refresh, eligibility, `posting_expired`, and attribution in the snapshot: accepted as written.*
- *Graham Cohick accepts revision 2 (2026-12-02, PR #6 approval), including the eligibility rule and the complete schema. Luke Campbell, Ryan Fusco (with his conditions above), and Graham Cohick have now each recorded acceptance; the implementation conditions above still apply.*

**DB-T03 criterion 1: Accepted by Luke Campbell (2026-12-02).** Use Moto for repeatable access-pattern tests without a separate local database process. Real GSI definitions and conditional/transaction behavior must be exercised; this does not claim live AWS validation or mark DB-T03 complete.

## Requests From Other Areas

Pointers to items defined in other areas that this area's owner has to act on. Answer each one where it's defined, then delete its row (see "Coordinating Across Areas" in `planning/architecture/AGENTS.md`).

| ID | Defined in | What's needed |
|---|---|---|
| DB-Q11 | this file | Resolved 2026-12-06: the match carries top-level `title`, `company`, and `location` that GSI3 projects, before the table is first deployed. |
| DB-I04 amendment D | this file; OPS-I05 | Accepted by all three owners on 2026-12-07. PR #82 supplies the key builder. |
| JDM-Q09 revision 2 | this file; JDM-015 | Luke Campbell: meet Ryan Fusco's conditions on revision 2 and build the correction (JDM-T13). Ryan Fusco and Graham Cohick have both accepted it (2026-12-02). |
