# services/notifier

The Notifier Lambda (instant emails and digests).

- **Area:** delivery
- **Owner:** Ryan Fusco
- **Tasks:** DEL-T05, DEL-T06
- **Provides:** none
- **Consumes:** DB-I03, DB-I05
- **Read first:** the root `AGENTS.md`, then `planning/architecture/delivery/AGENTS.md`, `implementation-plan.md`, and `architecture.md` (Interfaces).
- **Tests:** `python scripts/run_tests.py services/notifier`. Unit tests use no real AWS, network, or Docker (root `AGENTS.md`, "Rules for unit-testable, independent work").
