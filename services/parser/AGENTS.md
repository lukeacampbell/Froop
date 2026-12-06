# services/parser

The bank parser Lambda. Reads uploaded LaTeX as text only; never runs it (EB-009).

- **Area:** experience-bank
- **Owner:** Ryan Fusco
- **Tasks:** EB-T03 to EB-T07, EB-T10, EB-T11
- **Provides:** EB-I01 (with the API)
- **Consumes:** JDM-I04 (budget), DB-I02
- **Read first:** the root `AGENTS.md`, then `planning/architecture/experience-bank/AGENTS.md`, `implementation-plan.md`, and `architecture.md` (Interfaces).
- **Tests:** `python scripts/run_tests.py services/parser`. Unit tests use no real AWS, network, or Docker (root `AGENTS.md`, "Rules for unit-testable, independent work").
