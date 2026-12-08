# Database Test Plan

Owner: shared (Ryan Fusco, Graham Cohick, Luke Campbell). Phase 3 draft, 2026-12-07, written by Ryan Fusco's agent. Approved by: Graham Cohick (2026-12-08), Ryan Fusco (2026-12-08), Luke Campbell (2026-12-08, reported by Ryan Fusco). All three owners have approved.
Covers `database/implementation-plan.md` (DB-T01 to DB-T03) and DB-I01 to DB-I05 (with amendments). Layers and statuses are in `AGENTS.md` in this folder.

Tests live in `libs/froop_keys/` (`test_table.py`, `test_keys.py`, `test_access_patterns.py`, `test_no_hand_built_keys.py`). Every other folder's tests build their table from `froop_keys.testing`, which reads `infra/modules/data/table.json`.

### DB-TC-01: The table definition
Covers: DB-T01 (criteria 1 to 7), DB-I01
Type: unit
Preconditions: none
Steps: run `test_table.py`
Expected: keys, indexes and TTL match `table.json`; Terraform reads the same file.
Status: Pass

### DB-TC-02: Key builders and the item-type registry
Covers: DB-T02 (criteria 1 to 5), DB-I01 to DB-I05
Type: unit
Preconditions: none
Steps: run `test_keys.py`, `test_no_hand_built_keys.py`
Expected: every key comes from a builder; no folder builds a key by hand.
Status: Pass

### DB-TC-03: Every access pattern
Covers: DB-T03 (criteria 1 to 5), DB-I02, DB-I03, DB-I04, DB-I05
Type: unit
Preconditions: moto table
Steps: run `test_access_patterns.py`
Expected: each documented query returns what the interface says.
Status: Pass

### DB-TC-04: Item shapes agree with each writer
Covers: DB-I02 (experience items), DB-I03 (match delivery state), DB-I04 amendments A, C, D, DB-I05 amendment A
Type: integration
Preconditions: the writers' `contracts/` fixtures (bank library, Matcher, API)
Steps: write each item through its owner, read it through its consumer, using only builders
Expected: no field is missing or renamed. Audit amendments A, C, D for a test (new if none).
Status: Not Run

### DB-TC-05: Deployed table matches `table.json`
Covers: DB-T01 (criteria 1 to 7)
Type: integration
Preconditions: dev deployed; read-only role
Steps: compare `describe-table` on dev to `table.json` (keys, indexes, TTL attribute, billing mode)
Expected: identical. Scripted in OPS-T14's pre-flight.
Status: Not Run

### DB-TC-06: TTL and deletion leave nothing behind
Covers: DB-T01, DB-I01, WEB-012
Type: e2e
Preconditions: a test user's data (OPS-T14)
Steps: delete the bank and the user; query every partition and index for that `sub`
Expected: zero items remain apart from those with a TTL. See `SYS-TC-10`.
Status: Not Run
