# libs/froop_log

The shared logging helper: JSON logs and EMF metrics (OPS-I04).

- **Area:** build-and-operation (shared: Ryan Fusco coordinates; Graham Cohick and Luke Campbell co-own)
- **Owner:** all three owners
- **Tasks:** OPS-T08 (criteria 1 and 2)
- **Provides:** `froop_log.Logger` (JSON log lines with `service`, `environment`, `requestId`, and the trace IDs `sourceId`, `postingKey`, `sub`, `docId`) and `Logger.metric` (EMF in the `Froop` namespace, read by the dashboard and alarms in `infra/modules/ops/`). `froop_log.METRICS` lists the metric names and units.
- **Consumes:** the `FROOP_ENV` and `FROOP_METRICS_NAMESPACE` environment variables, both optional.
- **Read first:** the root `AGENTS.md`, then `planning/architecture/build-and-operation/AGENTS.md`, `implementation-plan.md` (OPS-T08), and `architecture.md` (OPS-I04).
- **Tests:** `python scripts/run_tests.py libs/froop_log`. Unit tests use no real AWS, network, or Docker.
- Never weaken the redaction: tokens, email addresses, resume text, job descriptions, and prompts must never reach a log (root `AGENTS.md`). A new metric is added to `METRICS` and to the ops module's dashboard together.
