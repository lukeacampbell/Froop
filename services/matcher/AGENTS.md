# services/matcher

Filters postings, ranks bank IDs, creates matches, and hands off render requests.

- **Area:** job-discovery-and-matching (Luke Campbell; Ryan Fusco contributes)
- **Owner:** Luke Campbell
- **Tasks:** JDM-T05 to JDM-T08, JDM-T13 (consumer side)
- **Provides:** JDM-I03
- **Consumes:** EB-I03, JDM-I04, DB-I04, DB-I05
- **Read first:** the root `AGENTS.md`, then `planning/architecture/job-discovery-and-matching/AGENTS.md`, `implementation-plan.md`, and `architecture.md` (Interfaces).
- **Tests:** `python scripts/run_tests.py services/matcher`. Unit tests use no real AWS, network, or Docker (root `AGENTS.md`, "Rules for unit-testable, independent work").
