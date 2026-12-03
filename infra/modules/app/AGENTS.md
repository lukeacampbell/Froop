# infra/modules/app

Cognito, API Gateway, the API Lambda, and CloudFront.

- **Area:** web-app-and-api
- **Owner:** Graham Cohick
- **Tasks:** WEB-T02 to WEB-T04
- **Provides:** none
- **Consumes:** OPS-I01 to OPS-I04
- **Read first:** the root `AGENTS.md`, then `planning/architecture/web-app-and-api/AGENTS.md`, `implementation-plan.md`, and `architecture.md` (Interfaces).
- **Tests:** `python scripts/run_tests.py infra/modules/app`. Unit tests use no real AWS, network, or Docker (root `AGENTS.md`, "Rules for unit-testable, independent work").
