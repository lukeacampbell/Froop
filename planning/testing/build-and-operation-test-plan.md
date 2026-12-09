# Build and Operation Test Plan

Owner: shared; Ryan Fusco coordinates. Phase 3 draft, 2026-12-07, written by Ryan Fusco's agent. Approved by: Graham Cohick (2026-12-08), Ryan Fusco (2026-12-08), Luke Campbell (2026-12-08, reported by Ryan Fusco). All three owners have approved.
Covers `build-and-operation/implementation-plan.md` (OPS-T01 to OPS-T13) and OPS-I01 to OPS-I05. The automation tasks that build more tests (OPS-T14 to OPS-T19) are `Proposed` in that plan. Layers and statuses are in `AGENTS.md` in this folder.

Offline checks: `scripts/test_*.py` (IAM scan, plan checks, image build, infra conventions, observability, workflows, repo layout), `libs/froop_logging/`, `libs/froop_runtime/`, and every `*.tftest.hcl` under `infra/`.

### OPS-TC-01: Repository layout and per-folder test runner
Covers: OPS-T01 (criteria 1 to 4)
Type: unit
Preconditions: none
Steps: `python scripts/run_tests.py`; `python -m pytest -q scripts`
Expected: all 11 folders pass, each in its own process; layout test passes.
Status: Pass

### OPS-TC-02: Bootstrap and modules, with mocked providers
Covers: OPS-T02 (criteria 1 to 5), OPS-T03 (criteria 1 to 4), OPS-T07 (criteria 1 to 4)
Type: integration
Preconditions: none
Steps: CI `terraform` job: validate and `terraform test` for every configuration; region variable rejects anything but `us-east-1`
Expected: pass; IAM scan (`check_iam.py`) finds no wildcard it forbids.
Status: Pass

### OPS-TC-03: Data resources
Covers: OPS-T04 (criteria 1 to 6), OPS-I02
Type: integration
Preconditions: `data.tftest.hcl`; read-only dev check
Steps: run the Terraform test; check buckets (block public access, lifecycle) and table on dev with a read-only role
Expected: matches the criteria. Task is In Progress; the live checks are recorded in its Status.
Status: Not Run

### OPS-TC-04: Images and the deployment contract
Covers: OPS-T05 (criteria 1 to 4), OPS-I01
Type: integration
Preconditions: Docker in CI only
Steps: CI `images` job; each image stops at start-up with a clear message when a variable is missing; `test_build_images.py`, `test_ci_images.py`
Expected: pass. Task is In Progress.
Status: Not Run

### OPS-TC-05: CI and deployment workflows
Covers: OPS-T06 (criteria 1 to 5)
Type: integration
Preconditions: none
Steps: `scripts/test_workflows.py`; CI `lint`, `unit-tests`, `web`, `terraform`, `terraform-plan`, `images`, `renderer-tex-tests`; `deploy.yml` refuses a plan with deletes
Expected: pass. Passed 2026-12-09: the CI jobs pass on every PR and on `main`, and the Protect main ruleset requires them (#142).
Status: Pass

### OPS-TC-06: Logging helper and EMF metrics
Covers: OPS-T08 (criteria 1 to 4), OPS-I04
Type: unit
Preconditions: none
Steps: `libs/froop_logging/test_logging.py`, `scripts/test_observability.py`
Expected: JSON logs with the agreed fields; metric names match the dashboard and alarms; no field for secrets. In Progress.
Status: Not Run

### OPS-TC-07: Budget alert
Covers: OPS-T09 (criteria 1 to 3)
Type: integration
Preconditions: `budget.tftest.hcl`
Steps: run the Terraform test; read the budget on dev
Expected: matches the criteria.
Status: Pass

### OPS-TC-08: Manual steps are documented and followable
Covers: OPS-T10 (criteria 1 to 3)
Type: e2e
Preconditions: `infra/RUNBOOK.md`; a teammate with a fresh clone
Steps: follow the runbook to the sign-in step (AWS-12)
Expected: no step is missing. Passed 2026-12-09: followed from a fresh clone (tests, no-change bootstrap plan, smoke run passed; tracker AWS-12); the two gaps found were fixed in the same PR.
Status: Pass

### OPS-TC-09: Git workflow
Covers: OPS-T13 (criteria 1 to 7)
Type: integration
Preconditions: GitHub settings
Steps: the three checks in criterion 7 (cross-owner PR, planning push, code push to `main`)
Expected: as the criterion says (amended by OPS-016 amendment E). Passed 2026-12-09: CODEOWNERS requested Luke Campbell on #144 (`services/matcher/`); planning PRs merge on checks alone; the `Protect main` ruleset rejects direct pushes (#142, AWS-16).
Status: Pass

### OPS-TC-10: Account setup and teardown
Covers: OPS-T11 (criteria 1 to 9), OPS-T12 (criteria 1 to 3)
Type: e2e
Preconditions: account holder
Steps: follow the teardown checklist after the course
Expected: zero resources; bill is $0 one cycle later. OPS-T12 is Deferred until after the course (teardown no later than 2027-02-23).
Status: Not Run

### OPS-TC-11: OPS-I03 and OPS-I05 interfaces
Covers: OPS-I03, OPS-I05 (amendments A, B)
Type: integration
Preconditions: none
Steps: IAM scan per Lambda role; the discovery worker's variables exist in the ingestion module
Expected: roles are least privilege; environment names match what the services read. Audit for a test of each variable (new if none).
Status: Not Run

### OPS-TC-12: Dev has no drift after a deploy
Covers: OPS-T03, OPS-T06
Type: e2e
Preconditions: a finished `deploy.yml` run
Steps: the read-only `terraform plan` for dev
Expected: no changes. Scripted into OPS-T15's after-deploy step. Passed 2026-12-09: smoke run 48212700931 waited for the Deploy of 568b9c8, then `PASS plan: dev has no drift`.
Status: Pass

### OPS-TC-13: Alarms and the dashboard fire and read correctly
Covers: OPS-T08 (criteria 1 to 4)
Type: e2e
Preconditions: dev deployed
Steps: put one test message in a DLQ; confirm the DLQ alarm goes to ALARM; remove it
Expected: alarm fires within its period. Part of `SYS-TC-11`.
Status: Not Run

### OPS-TC-14: Scripted live smoke run and its workflow
Covers: OPS-T14 (criteria 1 to 7), OPS-T15 (criteria 1 to 6)
Type: e2e (the script's own unit tests run against moto and fakes)
Preconditions: dev deployed; the `froop-dev` environment approves the smoke role; Bedrock cap headroom above the configured amount
Steps: start `smoke.yml` by hand; it runs `SYS-TC-02` to `SYS-TC-11` with a throwaway user, then the read-only plan (`OPS-TC-12`)
Expected: a pass or fail line per step and a run summary with no secrets; the throwaway user and everything under its `sub` (except TTL items) are gone afterwards, even when a step fails; the plan shows no changes. Run 48212700931 (2026-12-09, by hand) passed every step and the no-drift plan; OPS-T15 Done 2026-12-09 (AWS-13).
Status: Pass

### OPS-TC-15: Realistic-size limits
Covers: OPS-T16 (criteria 1 to 4)
Type: unit, plus a live variant
Preconditions: the synthetic posting and resume fixtures (`JDM-TC-17`, `EB-TC-12`); limits read from the Lambdas' configuration
Steps: run the fixtures through the Matcher's input builder and the parser with CountTokens working and denied; live, run `SYS-TC-12` inside OPS-T14
Expected: typical postings are not rejected for size; oversize postings are rejected for the documented reason with nothing truncated; the live rejection rate for typical postings stays under the configured threshold. Passed 2026-12-08: the offline tests pass in CI, and the live check (run by OPS-T14's smoke step) found 0 of 362 dev postings over the bound.
Status: Pass

### OPS-TC-16: Log privacy scan
Covers: OPS-T17 (criteria 1 to 3)
Type: unit, plus a live scan
Preconditions: canary text (resume phrase, posting phrase, email address, token-shaped string)
Steps: feed the canaries through each Lambda handler's success and failure paths offline (`EB-TC-14`, `DEL-TC-11`, `WEB-TC-14`); after a smoke run, scan each log group for the run's window (`SYS-TC-14`)
Expected: no canary in any log line; the scan reports only counts and log group names, and its own output holds no canary or real address.
Status: Not Run

### OPS-TC-17: Test-plan coverage check
Covers: OPS-T18 (criteria 1 to 3)
Type: unit
Preconditions: none
Steps: `python -m pytest scripts/test_check_test_plan.py` (in CI's `scripts/` tests)
Expected: it fails on an uncovered live task or interface, a duplicate case ID, a status outside `Not Run | Pass | Fail`, and a `Pass` on a case whose task is not Done; it passes on the repository's own plans.
Status: Not Run

### OPS-TC-18: Dashboard browser smoke
Covers: OPS-T19 (criteria 1 to 3)
Type: e2e
Preconditions: OPS-T14's throwaway user; OPS-T15's workflow
Steps: `SYS-TC-20` in a headless browser: sign in, open the Resume, Sources, Matches, Match and Settings screens, follow a PDF link
Expected: no console error and no failed request; it runs only from the smoke workflow, never on a pull request. Passed 2026-12-09 on dev (local run of the smoke with `SMOKE_BROWSER=1`): 5 screens and the PDF link, no console error or failed request.
Status: Pass
