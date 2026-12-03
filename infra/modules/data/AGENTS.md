# infra/modules/data

The table and buckets. `table.json` is the one table definition (DB-T01).

- **Area:** build-and-operation (shared); the table definition belongs to database
- **Owner:** all three owners
- **Tasks:** OPS-T04, DB-T01
- **Provides:** OPS-I02
- **Consumes:** DB-I01
- **Read first:** the root `AGENTS.md`, then `planning/architecture/build-and-operation/AGENTS.md`, `implementation-plan.md`, and `architecture.md` (Interfaces).
- **Tests:** `python scripts/run_tests.py infra/modules/data`. Unit tests use no real AWS, network, or Docker (root `AGENTS.md`, "Rules for unit-testable, independent work").
