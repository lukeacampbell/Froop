# infra/bootstrap

Run once by hand. Reuses the account's existing GitHub OIDC provider.

- **Area:** build-and-operation (shared)
- **Owner:** all three owners
- **Tasks:** OPS-T02
- **Provides:** the state bucket, OIDC deploy and plan roles, ECR repositories
- **Consumes:** OPS-001, OPS-004, OPS-005
- **Read first:** the root `AGENTS.md`, then `planning/architecture/build-and-operation/AGENTS.md`, `implementation-plan.md`, and `architecture.md` (Interfaces).
- **Tests:** `python scripts/run_tests.py infra/bootstrap`. Unit tests use no real AWS, network, or Docker (root `AGENTS.md`, "Rules for unit-testable, independent work").
