# Database Implementation Plan

Owners: Ryan Fusco (coordinator), Graham Cohick, Luke Campbell. This is a shared area, so every owner must agree to changes to this plan.
Date: 2026-11-19. Phase: Architecture Planning. State: Draft.

This plan builds the design in `architecture.md`: the table conventions (DB-I01), the item contracts (DB-I02 to DB-I05), and access patterns DB-AP01 to DB-AP20. DB-001 and DB-I01/I03/I04 base/I05 are Accepted as of 2026-11-21. DB-I02 is Accepted as of 2026-11-23 (DB-Q10). The DB-I04 regeneration amendment (amendment A) waits for Luke Campbell. Each area writes its own items, so this plan covers only what every area shares: the table definition, one set of key builders, and a test that each access pattern works. No application or test code exists yet. Phase 2 begins only after a human confirms it under `planning/AGENTS.md`.

**What the statuses mean here.** `Planned` means everything the task depends on is Accepted. `Blocked` means a named decision or interface still needs agreement before the task can be built.

**Order.** The table definition (T01) comes first, and `build-and-operation` provisions it (OPS-T04). Then the key builders (T02), which every area's code imports. Then the access-pattern tests (T03).

| Waiting on | Tasks it blocks |
|---|---|
| Nothing. DB-I04 amendment A (regeneration) was Accepted on 2026-12-06 | |

DB-I05 is Accepted.

**Amended 2026-12-02 for Jobicy (JDM-013) and one shared table definition. Agreed by: Ryan Fusco, Graham Cohick, and Luke Campbell (2026-12-02).** The Greenhouse keys (`gh.{boardToken}`, private sources, `BOARD#…#POSTINGS`, `SYSTEM#JDM`) are gone from this version. The Jobicy keys follow DB-I04 amendment B revision 2. The rest of that revision (eligibility, retention) was accepted by Graham Cohick in PR #6.

### DB-T01: Define the table
Depends on: DB-I01, DB-I04, DB-Q02, DB-001
Acceptance criteria:
1. One table per environment, with string key attributes `PK` and `SK`, and on-demand capacity.
2. **GSI1** (`GSI1PK`, `GSI1SK`) serves catalog sources (`CATALOG`), a source's subscribers (`SOURCE#{sourceId}#SUBSCRIBERS`), and a source's recent postings (`SOURCE#{sourceId}#POSTINGS`, sorted by `{publishedAt}#{postingKey}`).
3. **GSI2** (`GSI2PK`, `GSI2SK`) serves the digest buckets: `DIGEST#hourly#{UTC-hour}` and `DIGEST#daily#{UTC-date}`, sorted by `{sub}#{createdAt}#{postingKey}`.
4. **GSI3** (`GSI3PK`, `GSI3SK`) serves a student's matches by creation date. There is no local secondary index.
5. Each index projects only what its readers need; detail reads go to the base item:
   - GSI1: `title`, `location`, `expiresAt`, and `availability`, so the Matcher can filter recent postings without reading each one
   - GSI2: keys only
   - GSI3: `createdAt`, `renderStatus`, `notifyStatus`, `appliedAt`, `generation`, `pdfKey`, `title`, `company`, and `location` (criterion 5 amended by DB-Q11, 2026-12-06; the feed reads the three display strings directly).
6. The TTL attribute is `expiresAt` (epoch seconds), used by postings, cost counters, reservations, and replaced bank items.
7. The definition is one JSON file, `infra/modules/data/table.json`, in the shape of DynamoDB's `CreateTable` request. Terraform reads it to create the table (OPS-T04), and the shared test fixture in `libs/froop_keys` builds the same table in `moto` from it. Every area's unit tests then run against the real schema, and the two can't drift.
Status: Done (2026-12-06). Merged to `main` in PR #12. All seven criteria are built and tested in `libs/froop_keys/test_table.py`, and `ci.yml` runs them on every pull request and on `main` (green on `main`).

### DB-T02: Shared key builders and the item-type registry
Depends on: DB-T01, DB-I01 to DB-I05, JDM-013, DEL-020
Acceptance criteria:
1. `libs/froop_keys` builds every `PK`, `SK`, and index key in this design:
   - partition keys: `USER#{sub}`, `SOURCE#{sourceId}`, `POSTING#{postingKey}`, `COST#HOUR#{UTC-hour}`, and `COST#DAY#{UTC-date}`
   - sort keys: `PROFILE`, `SETTINGS`, `DOC#…`, `SUB#{sourceId}`, `MATCH#{postingKey}`, `WORK#{workId}`, `REGENREQ#{requestId}`, `COSTRES#{attemptId}`, `COST#HOUR#{UTC-hour}`, `META`, `DISCOVERY`, and `PENDING#{postingKey}`
   - index keys: `CATALOG`, `SOURCE#{sourceId}#SUBSCRIBERS`, `SOURCE#{sourceId}#POSTINGS`, `USER#{sub}#MATCHES`, and the digest bucket for the next send (DEL-020)
2. The one source ID is `jobicy.engineering`, and posting keys are `jobicy.{id}` (JDM-013). A posting key matches `[A-Za-z0-9._-]{1,200}`, so it's safe in S3 keys and URLs (DEL-Q15).
3. Every item carries `itemType`. A test fails if code writes an `itemType` that isn't in the Item Types table.
4. A helper checks an item's serialized size against the 300 KiB ceiling before it's written.
5. Every area's code imports these builders rather than formatting keys itself. Experience items are still written only through the experience-bank package (EB-010), which uses these builders internally.
Status: Done (2026-12-06) for criteria 1 to 5 as written, which don't list the regeneration keys. Merged to `main` in PR #13 and built and tested in `libs/froop_keys/test_keys.py`; `ci.yml` runs the tests on every pull request and on `main` (green on `main`). Regeneration keys (added 2026-12-06 on branch `DB-T02-regeneration-keys`, after DB-I04 amendment A was Accepted): `REGENREQ#{requestId}` (`regeneration_request`), and the work IDs `regen-upload:{docId}` and `regen:{requestId}:{postingKey}` (`upload_regeneration_work_id`, `match_regeneration_work_id`). A request ID must be a lower-case UUID. `RegenerationRequest` is in the registry and the Item Types table. Criterion 1's list now includes `REGENREQ#{requestId}`. Criterion 5 is now tested too: `libs/froop_keys/test_no_hand_built_keys.py` scans every non-test Python file under `services/` and `libs/` (except `libs/froop_keys` and `libs/experience_bank`, whose DOC# rule has its own test) for a string literal containing a key prefix taken from `keys.py`. It found no code that builds a key by hand, but four places read one apart with `removeprefix`: `services/api/froop_api/matches.py` (`MATCH#`; Graham Cohick), `services/matcher/discovery_fanout.py` and `services/matcher/match_dispatch.py` (`USER#`; Luke Campbell), and `services/notifier/digest.py` (`USER#`; Ryan Fusco). Each is on the test's allowlist with a "TODO: <owner> to move to key builders" reason; `froop_keys` has no key parser yet, so moving them needs one (proposed, not built).
Recovery checkpoint key (DB-I04 amendment D, accepted 2026-12-07): PR #82 implements the `SYSTEM#JDM` / `RECOVERY#{sweep}` builder, the `RecoveryCheckpoint` registry entry and the DB-AP26 test. JDM-T10 consumes the builder.
Implementation note (2026-12-03, from Luke Campbell's PR #13 review): every sort key that holds `createdAt` (GSI3SK, GSI2SK) uses it at exactly millisecond precision, `YYYY-MM-DDTHH:mm:ss.mmmZ`, built by `canonical_created_at`. Extra digits are truncated, and an impossible date is rejected. Without this, a whole-second value sorts after a fractional one in the same second, because `Z` sorts after `.`. The item's own `createdAt` attribute is stored as given. Accepted as a clarification of the `{createdAt}` part of DB-I04's GSI3 and DEL-020's GSI2 formats. Accepted by: Ryan Fusco (2026-12-06), Graham Cohick (2026-12-06), checked against `canonical_created_at` in `libs/froop_keys/keys.py`: one fixed-width form makes the string order equal the time order, and it doesn't change what the item stores. Accepted by Luke Campbell (2026-12-06): the fixed-width key preserves chronological feed and digest ordering.

### DB-T03: Test every access pattern
Depends on: DB-T01, DB-T02
Acceptance criteria:
1. For each current access pattern (DB-AP01 to DB-AP11, DB-AP13, DB-AP14, DB-AP16, DB-AP17, and DB-AP23 to DB-AP25), a test against `moto`'s fake DynamoDB (in the test process, with no Docker and no AWS account) writes sample items and answers the pattern. The table comes from the shared fixture (DB-T01 criterion 7). Superseded patterns (DB-AP12, DB-AP15, DB-AP18 to DB-AP20) have no test.
2. The one allowed scan, DB-AP16, is paginated, and its test resumes from a saved position.
3. Conditional writes block a second posting with the same key and a second match for the same student and posting.
4. A query for one student never returns another student's items.
5. When a new access pattern is added to `architecture.md`, it gets a test here before any code relies on it.
Status: Done (2026-12-07). Merged to `main` in PR #79; its tests pass in CI on `main` at commit 22a404e. `libs/froop_keys/test_access_patterns.py` now covers every pattern in criterion 1 (DB-AP01 to AP11, AP13, AP14, AP16, AP17, AP23 to AP25), plus DB-AP21 and AP22 (DB-I04 amendment A), criterion 2's paginated resume, and criteria 3 and 4. DB-AP02 and AP03 are tested here through `libs/experience_bank` (its real `DOC#CURRENT`, `DOC#UPLOAD#` and `DOC#ITEM#` layout), and DB-AP13 uses the Jobicy `availability` and `expiresAt` fields (DB-I04 amendment B).
