# libs/froop_logging

The logging helper every Lambda uses: JSON logs and EMF metrics (OPS-I04).

- **Area:** build-and-operation (shared: Ryan Fusco coordinates; Graham Cohick and Luke Campbell co-own)
- **Owner:** all three owners
- **Tasks:** OPS-T08
- **Provides:** OPS-I04's log and metric conventions. `Logger(service)` writes one JSON line per call with `service`, `environment`, `requestId` (`for_request(context)`), and the correlation keys `sourceId`, `postingKey`, `sub`, and `docId` (`bind(...)`). `emit_metric(name, value)` writes an EMF line; `METRICS` lists the standard metrics, which the dashboard and alarms in `infra/modules/ops` read by exact namespace and name.
- **Consumes:** nothing (standard library only).
- **Read first:** the root `AGENTS.md`, then `planning/architecture/build-and-operation/AGENTS.md`, `implementation-plan.md` (OPS-T08), and `architecture.md` (OPS-I04, OPS-Q15).
- **Tests:** `python scripts/run_tests.py libs/froop_logging`, and `python -m pytest scripts/test_observability.py` for the dashboard and alarms. Unit tests use no real AWS, network, or Docker.
- **Never weaken the redaction** (root `AGENTS.md`, "Never log"): fields named for tokens, email addresses, resume text, job descriptions, or prompts are dropped, and every string is scrubbed and cut short. Adding a standard metric means changing `METRICS`, `infra/modules/ops/dashboard.tf`, and their tests together.
- A change to anything under `libs/` rebuilds every image (OPS-004).
- **`message` is an event name** such as `bank_parsed`, never a sentence built from data. An exception's message is never logged (it can quote resume text): `exc=` writes `errorType` and `errorAt` only. A line with dropped fields carries `droppedFields`, a count.
- **Metric dimensions are small fixed sets** such as `Caller`. `sub`, `postingKey`, `docId`, and `sourceId` are refused as dimension names, and non-finite metric values raise `ValueError`.
