# services/renderer

The Renderer Lambda, the only image with TeX. Compiles only its own template (DEL-002).

- **Area:** delivery
- **Owner:** Ryan Fusco
- **Tasks:** DEL-T01 to DEL-T04
- **Provides:** DEL-I01
- **Consumes:** JDM-I03, EB-I03, DB-I03
- **Read first:** the root `AGENTS.md`, then `planning/architecture/delivery/AGENTS.md`, `implementation-plan.md`, and `architecture.md` (Interfaces).
- **Tests:** `python scripts/run_tests.py services/renderer`. Unit tests use no real AWS, network, or Docker (root `AGENTS.md`, "Rules for unit-testable, independent work").
