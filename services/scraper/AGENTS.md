# services/scraper

The Jobicy discovery worker. With Jobicy there is no separate dispatcher (JDM-014), so `services/dispatcher/` isn't created. Greenhouse tools live on the `feature/JDM-T01-greenhouse-local` branch.

- **Area:** job-discovery-and-matching
- **Owner:** Luke Campbell
- **Tasks:** JDM-T11, JDM-T12, JDM-T13
- **Provides:** JDM-I02
- **Consumes:** DB-I04 amendment B
- **Read first:** the root `AGENTS.md`, then `planning/architecture/job-discovery-and-matching/AGENTS.md`, `implementation-plan.md`, and `architecture.md` (Interfaces).
- **Tests:** `python scripts/run_tests.py services/scraper`. Unit tests use no real AWS, network, or Docker (root `AGENTS.md`, "Rules for unit-testable, independent work").
