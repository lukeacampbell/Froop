# infra/modules/resumes

The parser, the Renderer, the Notifier, and the digest schedules.

- **Area:** experience-bank and delivery
- **Owner:** Ryan Fusco
- **Tasks:** EB-T07, DEL-T07
- **Provides:** none
- **Consumes:** OPS-I01 to OPS-I04
- **Read first:** the root `AGENTS.md`, then `planning/architecture/experience-bank/AGENTS.md`, `implementation-plan.md`, and `architecture.md` (Interfaces).
- **Tests:** `python scripts/run_tests.py infra/modules/resumes`. Unit tests use no real AWS, network, or Docker (root `AGENTS.md`, "Rules for unit-testable, independent work").
