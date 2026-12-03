# libs/froop_keys

Every DynamoDB key and index key, the item-type registry, the item-size check, and the `moto` table fixture.

- **Area:** database (shared: Ryan Fusco coordinates; Graham Cohick and Luke Campbell co-own)
- **Owner:** all three owners
- **Tasks:** DB-T02, DB-T03
- **Provides:** DB-I01 to DB-I05 (key formats), the shared test table fixture (DB-T01)
- **Consumes:** infra/modules/data/table.json (DB-T01)
- **Read first:** the root `AGENTS.md`, then `planning/architecture/database/AGENTS.md`, `implementation-plan.md`, and `architecture.md` (Interfaces).
- **Tests:** `python scripts/run_tests.py libs/froop_keys`. Unit tests use no real AWS, network, or Docker (root `AGENTS.md`, "Rules for unit-testable, independent work").
