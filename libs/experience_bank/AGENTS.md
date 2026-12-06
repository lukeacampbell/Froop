# libs/experience_bank

The only code that reads or writes `DOC#` items (EB-010).

- **Area:** experience-bank
- **Owner:** Ryan Fusco
- **Tasks:** EB-T01, EB-T02, EB-T04, EB-T09, EB-T10
- **Provides:** EB-I03
- **Consumes:** DB-I01, DB-I02
- **Read first:** the root `AGENTS.md`, then `planning/architecture/experience-bank/AGENTS.md`, `implementation-plan.md`, and `architecture.md` (Interfaces).
- **Tests:** `python scripts/run_tests.py libs/experience_bank`. Unit tests use no real AWS, network, or Docker (root `AGENTS.md`, "Rules for unit-testable, independent work").
