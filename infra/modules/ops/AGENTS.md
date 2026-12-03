# infra/modules/ops

Alarms, SNS, the dashboard, and the budget.

- **Area:** build-and-operation (shared)
- **Owner:** all three owners
- **Tasks:** OPS-T08, OPS-T09
- **Provides:** OPS-I04
- **Consumes:** OPS-I01
- **Read first:** the root `AGENTS.md`, then `planning/architecture/build-and-operation/AGENTS.md`, `implementation-plan.md`, and `architecture.md` (Interfaces).
- **Tests:** `python scripts/run_tests.py infra/modules/ops`. Unit tests use no real AWS, network, or Docker (root `AGENTS.md`, "Rules for unit-testable, independent work").
