# services/api

The API Lambda (FastAPI + Mangum).

- **Area:** web-app-and-api
- **Owner:** Graham Cohick
- **Tasks:** WEB-T01, WEB-T03, WEB-T05 to WEB-T10
- **Provides:** WEB-I01, WEB-I02
- **Consumes:** EB-I01, EB-I03, JDM-I01, JDM-I05, DB-I01 to DB-I05
- **Read first:** the root `AGENTS.md`, then `planning/architecture/web-app-and-api/AGENTS.md`, `implementation-plan.md`, and `architecture.md` (Interfaces).
- **Tests:** `python scripts/run_tests.py services/api`. Unit tests use no real AWS, network, or Docker (root `AGENTS.md`, "Rules for unit-testable, independent work").
