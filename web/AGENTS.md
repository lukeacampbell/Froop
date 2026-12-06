# web

The React dashboard.

- **Area:** web-app-and-api
- **Owner:** Graham Cohick
- **Tasks:** WEB-T11 to WEB-T16
- **Provides:** none
- **Consumes:** WEB-I01, WEB-I02
- **Read first:** the root `AGENTS.md`, then `planning/architecture/web-app-and-api/AGENTS.md`, `implementation-plan.md`, and `architecture.md` (Interfaces).
- **Tests:** `npm test` in `web/` (Vitest). `scripts/run_tests.py` covers the Python folders only. Also `npm run typecheck`, `npm run lint` (ESLint; any warning fails), and `npm run generate:types` after an API change. Unit tests use no real AWS, network, or Docker (root `AGENTS.md`, "Rules for unit-testable, independent work").
