# Test Planning AGENTS.md

This folder is Phase 3 (Test Planning) of `planning/AGENTS.md`. It says **how Froop is tested and what each test must show**. Test code is a later job (Phase 4, or a `Planned` task in an implementation plan); no code is written here.

Status of this folder: **Draft, written 2026-12-07** by Ryan Fusco's agent at Ryan's request. The project is still in Phase 2, so this is early planning work. Every plan below is a draft until its owner approves it (see "Review").

## Files

| File | Owner | Holds |
|---|---|---|
| `experience-bank-test-plan.md` | Ryan Fusco | `EB-TC-` cases |
| `delivery-test-plan.md` | Ryan Fusco | `DEL-TC-` cases |
| `job-discovery-and-matching-test-plan.md` | Luke Campbell | `JDM-TC-` cases |
| `web-app-and-api-test-plan.md` | Graham Cohick | `WEB-TC-` cases |
| `database-test-plan.md` | shared | `DB-TC-` cases |
| `build-and-operation-test-plan.md` | shared (Ryan coordinates) | `OPS-TC-` cases: Terraform, CI, observability |
| `system-test-plan.md` | owned by the phase; Ryan coordinates the live runs | `SYS-TC-` cases: end-to-end flows, cross-area contracts, security and privacy |

Format and rules come from `planning/AGENTS.md` ("File Formats", "Phase 3", "Phase 4"). A case's `Status:` is its progress; there are no separate progress files. In Phase 4, a failing case links its GitHub issue.

## How to read a plan

- **`Status: Pass`** on a unit case means: its task is `Done` and the task's tests passed in CI on `main`, as the task's own `Status:` line records. It is not a fresh run.
- **`Not Run`** is the default for every live, integration, or new case, and for cases of a task that is `In Progress`.
- Each case has a **Type**: `unit` (offline, no AWS), `integration` (offline, crosses a folder's contract or Terraform), or `e2e` (live on dev, or a browser).
- Cases marked **new** have no test yet. They say what is missing, so that Phase 4 or a Proposed task can build it.
- **Coverage is by task.** A case names the task and the criteria it covers; the per-task check is OPS-T18's script (`python scripts/check_test_plan.py`, in CI's `scripts/` tests) and the per-criterion check is the Phase 3 review.

## Layers: what runs where, when, and at what cost

| Layer | What | Runs where and when | Cost |
|---|---|---|---|
| L0 Offline unit and contract | Every folder's tests (moto, botocore Stubber, faked Jobicy HTTP); interface fixtures in each `contracts/` | `python scripts/run_tests.py`; CI `unit-tests` on every PR and push to `main`; `deploy.yml` re-runs them before an apply | Free |
| L1 Offline realistic-size | The same tests fed live-sized Jobicy postings and sample resumes, with limits read from configuration (OPS-T16) | CI, in L0 | Free |
| L2 Infrastructure | `terraform validate` and `terraform test` with mocked providers; the read-only `terraform plan` for dev; Renderer TeX tests in the renderer image; image start-up checks | CI `terraform`, `terraform-plan`, `renderer-tex-tests`, `images` | Free (plan uses the read-only OIDC role) |
| L3 Dashboard | Type check, Vitest, build; later a browser smoke against dev (OPS-T19) | CI `web` job; browser smoke after the demo | Free |
| L4 Live smoke on dev | A script runs AWS-38 to AWS-43 with a throwaway Cognito user: upload, parse, subscribe, Matcher, Renderer, signed link, email, delete, DLQ redrive (OPS-T14) | A manual (`workflow_dispatch`) or after-deploy workflow with approval (OPS-T15); also from a laptop | Small but real: a few Bedrock calls, a few SES sends to verified addresses, cents of Lambda. Capped (see below) |
| L5 Security and privacy | Log scan for resume text, emails, tokens; hostile `.tex`; per-`sub` isolation | Offline canary tests in L0 (OPS-T17); live part rides on L4 | Free offline; L4's cost live |
| L6 Demo checklist | The short list below, run by a person on the day | Before the demo | Free |

A change is gated on L0 to L3 in CI. L4 never runs on a pull request, because it spends money and needs the dev account; it runs when someone starts it or after a deploy.

## Automating the live run (L4), as planned

They are built as OPS-T14 (Done 2026-12-08, `scripts/smoke_dev.py`) and OPS-T15 (`.github/workflows/smoke.yml`, In Progress until its role is applied, AWS-51).

- **Authentication.** The workflow assumes a dedicated smoke role by GitHub OIDC (same pattern as OPS-T06; no stored AWS keys). The role may only act on the dev stack. The test Cognito user is created at the start of the run with a generated one-time password that lives in memory, and it is deleted at the end. No test password is kept in the repository, in CI settings, or in logs. Whether the dev app client allows a script sign-in flow, or the run uses the hosted-UI code flow as AWS-37 did, is an open question for Graham (OPS-T14).
- **Email.** SES is in the sandbox, so the run sends only to an address already verified. That address comes from a `froop-dev` environment variable at run time and is never written in the repository or in logs. The run checks the send by the Match delivery state and the Notifier's log counts, not by reading a mailbox. A person opens the real email once, for the demo.
- **Clean-up.** Every item and object the run makes lives under the test user's `sub`, so clean-up deletes through the supported paths (`DELETE /experience`, then the Cognito user). The run fails if anything under that `sub` remains. It never deletes shared items.
- **Cost limits.** The run reads the Bedrock hourly and daily caps and stops if less than a set headroom is left. It makes one resume, a bounded number of postings, and at most one instant and one digest email. It does not turn on `schedule_enabled` or `digest_schedules_enabled` (AWS-36); those stay a human step.
- **Result.** The run prints a pass/fail line per step with no resume text, emails, tokens, or account IDs. A person copies the run link and date into the case `Status:` and the deploy tracker (AWS-38 to AWS-43).

## Review

- Every plan here is `Proposed` for its owner. Nobody's approval is recorded unless the owner writes it. Each plan's header has an `Approved by:` line; it stays `_none yet_` until the owner fills it.
- `system-test-plan.md` and the build-and-operation plan need all three owners.
- Cases that test another area's behavior say so in `Preconditions`; that area's owner reviews them.
- Phase 3 ends only when a human has approved every plan (`planning/AGENTS.md`).

## Demo checklist (L6)

Run the day before and the morning of the demo (details in `planning/demo-plan.md`). Each line points to the case that proves it.

1. CI is green on `main`; the dev deploy matches it (`SYS-TC-18`).
2. Sign in on the dashboard URL; `GET /me` works (`SYS-TC-01`).
3. Upload the demo `.tex`; the bank shows (`SYS-TC-02`).
4. Subscribe; discovery ran; the Matcher made a match (`SYS-TC-03`, `SYS-TC-04`, `SYS-TC-05`).
5. The match has a one-page PDF; its signed link opens (`SYS-TC-06`).
6. The email reaches the verified demo address (`SYS-TC-07`).
7. Daily-delivery backfill is understood: instant email only for new discoveries (`SYS-TC-08`).
8. Spend is inside the caps; no DLQ backlog; alarms quiet (`SYS-TC-17`, `SYS-TC-11`).
9. Delete the demo bank afterward (`SYS-TC-10`).

## What not to do

- Don't write test code in Phase 3. Propose it as a task.
- Don't put real emails, tokens, account IDs, resume text, or job descriptions in a plan, a case, or a run log.
- Don't run L4 against anything but dev, or from a pull request.
