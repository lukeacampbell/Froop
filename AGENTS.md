# Froop AGENTS.md

This file tells agents how to work in the Froop repository. Read it before you read or write any code.

Froop is a CS 1660 group project: its intended deployed discovery uses Jobicy, with Greenhouse tools retained locally, and it finds job postings and builds a tailored one-page LaTeX resume for each match, using only the student's own words. It runs on AWS (Lambda, DynamoDB, S3, SQS, Bedrock, SES, Cognito, API Gateway, CloudFront), deployed with Terraform and GitHub Actions.

## The planning docs are the source of truth

`planning/` says **what** Froop builds, **why**, and **how we know it works**. Code says **how** it currently works. When the two disagree, stop and fix the disagreement. Don't quietly pick one.

Before you write code, read, in order:
1. `planning/AGENTS.md`: the phases, the rules for each phase, and the ID formats.
2. `planning/architecture/AGENTS.md`: owners, shared ownership, and how areas coordinate.
3. The area `AGENTS.md` for the code you're touching (see "Code Map" below). It says what you may do there without asking.
4. That area's `implementation-plan.md`: the task you're working on, its dependencies, and its acceptance criteria.
5. That area's `architecture.md`: **Interfaces** (the contracts you must follow exactly) and **Decisions** (why the design is the way it is).
6. The Interfaces of every area your code calls or is called by.

`planning/architecture/revised-rfc/Froop_revised_architecture.md` is the one-document summary of the whole system as it stands. It includes Accepted decisions only.

Order of authority: Accepted decisions > approved plans > Architecture Review > Initial Architecture. An item marked `Proposed` is not agreed: don't build on it.

## Current phase

The current phase is marked **(current)** in the table in `planning/AGENTS.md`. Only a human changes it.

- **The project is in Phase 2 (Implementation)** as of 2026-12-02, agreed by all three owners. Build any task whose status is `Planned`. A `Blocked` task waits until the item blocking it is `Accepted` (the per-task gate in `planning/AGENTS.md`).
- **Early starts:** a task listed under "Early Starts" in `planning/AGENTS.md` may be implemented before Phase 2, under the Phase 2 rules, for that task alone. A task counts only once all three owners have recorded their agreement in its row.
- **In Phase 2 (Implementation),** code is written only for tasks in an `implementation-plan.md`, and only once the task's status is `Planned`.

Luke Campbell's earlier scoped approvals (JDM-T01, JDM-T11, JDM-T12) are now covered by Phase 2. Their cross-owner Jobicy contracts are still tracked in JDM-Q07 and DB-I04 amendment B.

## Code Map

Each folder belongs to exactly one area. The area's owner decides what changes there; the area's `AGENTS.md` says what an agent may do without asking. Folder layout comes from OPS-007, OPS-004, and OPS-012.

| Folder | Area (owner) | What it holds | Tasks | Contracts it provides |
|---|---|---|---|---|
| `services/api/` | web-app-and-api (Graham Cohick) | The API Lambda (FastAPI + Mangum) | WEB-T01, WEB-T03, WEB-T05 to WEB-T10 | WEB-I01, WEB-I02 |
| `web/` | web-app-and-api (Graham Cohick) | The React dashboard | WEB-T11 to WEB-T16 | — |
| `services/parser/` | experience-bank (Ryan Fusco) | The Bank parser Lambda | EB-T03 to EB-T07 | EB-I01 (with the API) |
| `libs/experience_bank/` | experience-bank (Ryan Fusco) | The only code that reads or writes the experience bank | EB-T01, EB-T02, EB-T04 | EB-I03 |
| `services/renderer/` | delivery (Ryan Fusco) | The Renderer Lambda (the only image with TeX) | DEL-T01 to DEL-T04 | DEL-I01 |
| `services/notifier/` | delivery (Ryan Fusco) | The Notifier Lambda | DEL-T05, DEL-T06 | — |
| `services/dispatcher/`, `services/scraper/`, `services/matcher/` | job-discovery-and-matching (Luke Campbell; Ryan Fusco contributes to the Matcher) | Discovery, deduplication, and ranking | JDM-T01 to JDM-T09 | JDM-I01 to JDM-I05 |
| the budget reservation package in `libs/` | job-discovery-and-matching (Luke Campbell) | Bedrock cost reservations for the parser and the Matcher | JDM-T05 | JDM-I04 |
| the key-builder package in `libs/` (for example `libs/froop_keys/`) | database (shared) | Every DynamoDB key and index key, and the item-type registry | DB-T02, DB-T03 | DB-I01 to DB-I05 |
| the logging helper in `libs/` | build-and-operation (shared) | JSON logs and EMF metrics | OPS-T08 | OPS-I04 |
| `infra/bootstrap/`, `infra/modules/data/`, `infra/modules/ops/`, `infra/envs/` | build-and-operation (shared) | Bootstrap, the table and buckets, alarms and budget, the environment | OPS-T02 to OPS-T09 | OPS-I01 to OPS-I05 |
| the table definition in `infra/modules/data/` | database (shared) | The table, its indexes, and TTL | DB-T01 | DB-I01 |
| `infra/modules/app/` | web-app-and-api (Graham Cohick) | Cognito, API Gateway, the API Lambda, CloudFront | WEB-T02 to WEB-T04 | — |
| `infra/modules/resumes/` | experience-bank and delivery (Ryan Fusco) | The parser, the Renderer, the Notifier, and the digest schedules | EB-T07, DEL-T07 | — |
| `infra/modules/ingestion/` | job-discovery-and-matching (Luke Campbell) | The dispatcher, scraper, Matcher, and their queues | JDM-T10 | — |
| `.github/workflows/` | build-and-operation (shared) | `ci.yml` and `deploy.yml` | OPS-T06, WEB-T16 | — |

Shared packages whose folder name isn't fixed above get their name from the task that creates them. Once a folder exists, its own `AGENTS.md` (added by OPS-T01) names its area and tasks.

## Rules for writing code

- **Trace every change to a task.** Use the task ID in the branch name, commit messages, and PR description (for example `EB-T04: parse Jake's Resume entries`).
- **Build only what the task says.** If something is needed and no task covers it, propose a task in the area's `implementation-plan.md` and get it approved. Don't build it first.
- **Follow interfaces exactly.** An interface in an area's `architecture.md` is a contract between owners. If code needs it to change, update the planning docs in both areas first (or in the same PR), and get both owners' acceptance.
- **Stay in your area.** Don't edit another area's folders. If you need something from another area, use its interface, or ask through an Open Question in the planning docs.
- **Use the shared packages, never their internals.** Read and delete the experience bank only through `libs/experience_bank` (EB-010). Build DynamoDB keys only with the key builders (DB-T02). Reserve Bedrock spend only through the reservation package (JDM-I04).
- **Write a unit test for each acceptance criterion.** A task is Done only when they pass in CI (OPS-005).
- **Update the task's status** in `implementation-plan.md` when you start (`In Progress`) and finish (`Done`).
- **When the code teaches you something** (an approach fails, an assumption is wrong), record a `Proposed` decision or an Open Question in the area's `architecture.md`. Don't work around it silently.

## Rules for unit-testable, independent work

*Added 2026-12-02 so all three owners can build at the same time. Agreed by: Ryan Fusco, Graham Cohick, and Luke Campbell (2026-12-02).*

- **Thin handlers.** A Lambda handler only parses the event, calls plain functions, and returns their result. Business logic lives in functions that take their AWS clients (or a small repository object) as arguments, and never create clients at import time.
- **Unit tests use no real AWS, network, or Docker** (OPS-T06 criterion 5):
  - DynamoDB, S3, and SQS run against `moto`.
  - Bedrock calls go through botocore's `Stubber` or a fake client. `moto` doesn't fake model calls.
  - HTTP to Jobicy is faked.
- **One shared table schema.** Every test that touches DynamoDB builds its table with the shared fixture in `libs/froop_keys` (`froop_keys.testing`), which reads `infra/modules/data/table.json` (DB-T01). Nobody hand-writes a test table.
- **Use another area only through its contract:**
  - a shared package (`libs/froop_keys`, `libs/experience_bank`, the reservation package, the logging helper), or
  - an interface fixture: a sample payload plus a validator for each message in an `Accepted` interface, kept in the providing folder's `contracts/` directory. Publishing it is part of the providing task. Consumers test against the fixture, never against the other area's running code.
- **If the package you need isn't built yet,** code against its interface in `architecture.md` with a fake in your own tests, and switch to the real package when it lands. Don't wait, and don't build it yourself.
- **Each folder tests on its own.** `python scripts/run_tests.py <folder>` runs one folder's tests; with no argument it runs every folder, each in its own process (see the root `README.md`).

## AWS deploy tracker

`planning/architecture/build-and-operation/aws-deploy-tracker.md` is the living checklist for getting Froop onto AWS dev (due 2026-12-09).
- Read it before any AWS or deploy work.
- Whoever performs, verifies, or unblocks an AWS step updates that step's row in the same change: status, evidence, and date.
- It never contains secrets, secret ARNs, email addresses, or tokens.
- Planning-only edits to it go through a planning PR that needs no approval (OPS-016 amendment E). The `aws-deploy-tracker` subagent (`.claude/agents/`) can reconcile it on request.

## Project status view

`README.md` opens with a **Project status** section (between `<!-- project-status:start -->` and `<!-- project-status:end -->`): the phase, the deadline, task counts per area, deploy-tracker counts per stage, and what blocks the demo.

- **Keep it current.** Any change that moves a task's `Status:` line, changes the phase, or changes an AWS deploy tracker row updates the counts, the "Where we are" line and the date in the same commit.
- **Count from the source:** the `Status:` lines in each area's `implementation-plan.md` (Done / In Progress / Planned / Blocked) and the Status column of `aws-deploy-tracker.md`. Don't estimate.
- It is planning, so its PR needs no approval (OPS-016 amendment E). Never put secrets, emails or account IDs in it.

## Every copy of a status moves together

*Added 2026-12-07 after a reconcile found task statuses, tracker rows, and PR numbers that had drifted apart (DEL-T08's file summary, AWS-40, OPS-Q14's PR reference). Agreed by: Ryan Fusco and Graham Cohick (2026-12-07). Luke Campbell's agreement was reported by Ryan Fusco (2026-12-07); Luke confirms it by adding his name here.*

A task's `Status:` line is the source. Every other place that repeats it is a copy, and copies are updated in the **same commit or PR** as the source, never later.

- **When a `Status:` line changes,** search for the task ID (`git grep -n <TASK-ID> -- planning README.md`) and update every copy that states its status or its PR:
  - the area's `AGENTS.md` file summary (the `implementation-plan.md` row);
  - each `aws-deploy-tracker.md` row that names the task, and the tracker's "Last updated" line;
  - the README Project status view (counts, "Where we are", "Blocking the demo").
- **When a decision becomes Accepted** and it changes what the system does, update `planning/architecture/revised-rfc/Froop_revised_architecture.md` and its "Last updated" date in the same change.
- **When a PR merges, closes, or is replaced,** update the planning lines that cite its number. A replacement PR names the one it replaces on its `Related PRs:` line.
- **A conditional note** ("stays Blocked until X") gets a dated *Superseded* or *Resolved* note when X happens.
- **Stacked PRs:** before merging a PR with `--delete-branch`, run `gh pr list --base <its branch>`. Retarget each one to `main` first (`gh pr edit <n> --base main`). Deleting a base branch makes GitHub close every PR stacked on it, and a closed PR whose base is gone can't be reopened.
- **Reviewers check it:** a PR that moves a `Status:` line but leaves a stale copy has a blocking finding.
- **Session-end reconcile** (below) includes running the `git grep` above for each task touched.

## Agent roles

Two role files in `.claude/agents/templates/` apply to every agent, whatever tool it runs in (Claude Code, Codex, Antigravity, or another). Each one adds to this file and never overrides it.

- **At the start of every new session,** before any other work, ask the person: "Should I follow the orchestrator rules (`.claude/agents/templates/orchestrator.md`) for this session?"
  - If they say yes, read that file and follow it for the rest of the session.
  - If they say no, carry on under this file alone.
  - Skip the question if you were started by another agent, or the person has already answered it in this session.
  - If no person can answer (a CI job, a scheduled run, or a cloud agent nobody is watching), don't wait: carry on under this file alone.
- **Whenever you review a pull request or are asked to merge one,** read and follow `.claude/agents/templates/pr-review.md`. You don't need to be asked to. Under it, an agent never merges on its own: it proposes the merge with its reasons, and merges only when the person says to.

Claude Code also loads both files as agents (`orchestrator`, `pr-review`). Other tools read them as plain instructions; ignore the header block at the top of each file.

## Reconcile at session start and end

Planning, code, PRs and ideas drift apart. Check that they agree at the start and end of each working session, not on every push (too costly).

- **At session start**, after the latest-main check, and before you build anything:
  - List the open PRs (`gh pr list`). Read any that share your task, or touch your interface or files.
  - Find the task's `Status:` line. Check that it matches the code and PRs: merged code still marked by its branch, a `Planned` task with an open PR, or a `Done` task with open work.
  - Search for an open PR for your task ID (`gh pr list --search <TASK-ID>`). If one exists, continue or review it; don't open a second one.
- **At session end**, before you stop:
  - Update the `Status:` line of every task you touched. Then update every copy of it ("Every copy of a status moves together").
  - Update the deploy tracker rows you changed, and the README Project status view.
  - Record anything the code taught you as a `Proposed` decision or an Open Question.
  - Note any idea, follow-up, or contradiction you found in the area that owns it, rather than leaving it in chat.
- **Fix what you own** in the same change. Flag the rest to its owner as an Open Question; don't edit another area.
- A **long session** also reconciles after each merge it makes. An orchestrator does this once for all its agents, not once for each agent.

## One open pull request per task

Before you open a pull request, search for an open one for the same task (`gh pr list --search <TASK-ID>`).
- If one exists, add to it or review it.
- Open a second PR for the same task only when it is stacked on the first, or is a planned follow-up.
- In that case, name the other PRs on the `Related PRs:` line of the template. CI's duplicate check fails otherwise (OPS-T06).

## Git workflow

*Accepted in OPS-016 (`planning/architecture/build-and-operation/architecture.md`, all three owners, 2026-12-02) and in force. The "Start from the latest" rule is a later addition confirmed by Luke Campbell (2026-12-04) and Graham Cohick (2026-12-06). The full rules and their reasons are in OPS-016.*

- **Start from the latest, every time.** Before you start any work, including each new agent session, run `git fetch`, then compare your branch with `origin/main` (`git status -sb`, `git log HEAD..origin/main`).
  - Bring the new commits in first: pull `main`, or merge or rebase `main` into your branch.
  - If the new commits touch the task, interface, or files you're about to work on, reread them before writing anything.
  - Never start from a stale copy. A teammate may already have changed, answered, or replaced what you're about to build.
  - **The check is automated:** `sh .githooks/check-latest.sh` fetches and lists any new commits on `origin/main`, with the files they change. Claude Code runs it at session start and on prompts (`.claude/settings.json`). Any other agent runs it as its first command.
  - **Turn on the git hooks once per clone:** `git config core.hooksPath .githooks`. After that, checking out a branch warns when it's behind, and a commit is blocked on a stale `main` or on a branch behind its upstream. To skip once, set `FROOP_SKIP_LATEST_CHECK=1`.
- **Every change goes through a pull request (OPS-016 amendment E).** Code is anything under `services/`, `libs/`, `web/`, `infra/`, `.github/`, `.githooks/`, or `.claude/`, plus any test, Dockerfile, or dependency file. Everything else, such as `planning/` and this file, is planning.
- **Planning PRs:** pull first, make one logical change per PR, start the title with the item's ID, and merge it the same day once checks pass; a planning-only PR needs no approval. Edit only your own area's items. Mark anything that concerns another owner `Proposed`.
- **Code branches:** `<TASK-ID>-<short-slug>` (`EB-T04-jakes-resume-entries`), or `fix/<issue-number>-<short-slug>` for a Phase 4 or 6 issue. Use one task per branch. Bring in `main` often, and push the same day.
- **Commits** start with the task or decision ID: `EB-T04: parse Jake's Resume entries`.
- **Pull requests** fill in the template. Open them as drafts early. Explain any PR over about 1,000 changed lines.
- **A draft means blocked** (OPS-016 amendment D, accepted by all three owners 2026-12-07):
  - A PR stays a draft while it is blocked (another PR, a decision, a deploy, or unfinished work), and its description names the blocker on a `Blocked by:` line.
  - Only its author updates a draft. Nobody is asked to review it, and agents don't review it unless the person they work for names that PR.
  - When nothing blocks it and CI passes, the author publishes it (`gh pr ready <n>`). Publishing is the request for review.
  - Requested changes are fixed on the ready PR, with a re-review asked there; it goes back to draft only if it becomes blocked again.
- **Reviews of code PRs:**
  - one approval from someone other than the author (OPS-016 amendment B, accepted by all three owners 2026-12-03)
  - more only when the PR description names reviewers it needs, its task or decision says which owners must review its code, or the owner of a folder it touches asks on that PR to review it
  - `CODEOWNERS` still requests reviews automatically, including all three owners on shared folders, but their approval isn't required by default
- **The review cycle** (OPS-016 amendment C):
  1. The author opens the PR.
  2. Another owner reviews it, and either agrees or leaves comments or requested changes.
  3. If there are comments or requested changes, the author fixes them and asks for a re-review. The cycle repeats.
  4. **Agreement counts in any form:** a GitHub approval, or a review or comment in which that owner says they agree, that their points are resolved, or that nothing blocks. A later comment that resolves their points replaces their earlier "changes requested" review. GitHub doesn't let an author approve their own PR, so a reviewer's comment is often the only agreement there is.
  5. **The author may merge their own PR** once the reviewer has agreed, no other owner has an objection still open, and checks pass.
  6. **Forced merge:** if the person tells an agent to merge without that agreement, the agent first warns them in plain words that it skips another owner's agreement, then merges.
- **Acceptance** is written on the item as `Accepted by: <name> (<date>)`, by that owner or at their instruction. Add `PR #<n>` when the acceptance is a PR approval. Never record anyone else's acceptance.
- **Contract changes are agreed first,** in planning, before the code that depends on them merges.
- **Phase changes and early starts** are an edit to the phase table in `planning/AGENTS.md`, made only after all three owners record their agreement there.
- **Squash-merge** once the approvals are in and checks pass. Delete the branch afterward, after retargeting any PR stacked on it to `main` (see "Every copy of a status moves together").
- **Keep out of git:** generated data, catalogs, and files over 1 MB.
- **Agents:**
  - Put code on a branch and open a draft PR.
  - Open planning PRs only when the person you work for asks, and merge them once checks pass.
  - Never push code to `main`, force-push a shared branch, deploy, or record anyone's acceptance.
  - Approve a PR only at a person's word: never on your own, only when the person you work for, who isn't the PR's author, tells you to approve that PR. The approval is theirs, submitted from their account by you; they give the okay and don't have to click it themselves.
  - Approving also merges: when the person tells you to approve a PR, merge it in the same step if, after the approval, it meets every merge rule (not a draft, no conflict, required checks pass, the approvals it needs are in, no changes requested, and no blocking finding in your review). If it doesn't, approve only and say what's missing. Don't ask again.
  - Merge only under a person's supervision: never on your own, only when the person you work for says to merge that PR, and following `.claude/agents/templates/pr-review.md`. The PR's merge rules (approvals, checks) still apply unless that person explicitly overrides them after you warn them.

## Rules every component follows

- **A student is their Cognito `sub`,** taken from the sign-in token by the API and never from a request (WEB-005, WEB-I02). Every item and object a student owns is stored under that `sub`.
- **A student's words are never changed.** No code rewrites, paraphrases, or generates resume text (RFC non-goal "no AI-written resume text").
- **Uploaded LaTeX is never run.** The parser reads it as text (EB-009). The Renderer compiles only its own template with allowed macros (DEL-002).
- **Never log** tokens, email addresses, resume text, job descriptions, or prompts (OPS-I04, WEB-005).
- **No secrets in the repository** or in CI settings. CI reaches AWS only through OIDC (OPS-005). The only secret is the CloudFront signing key (OPS-I03, OPS-014).
- **Configuration comes from environment variables** that Terraform sets (OPS-I01). Cost caps, models, and limits are never hard-coded (OPS-002, OPS-006, OPS-010).
- **Everything runs in `us-east-1`** (OPS-006, OPS-T02 criterion 3): every resource, Bedrock model, Terraform provider and backend, CI step, `aws` CLI command, and boto3 client, including local runs and tests.
  - Terraform takes the region from an `aws_region` variable that defaults to `us-east-1` and rejects any other value.
  - CI takes it from the `froop-dev` environment's `AWS_REGION` variable, which is `us-east-1`.
  - Lambda code uses the region Lambda sets and never names one. Tests that build clients pass `region_name="us-east-1"`.
  - Running something yourself: check `aws configure get region`, or pass `--region us-east-1`.
- **Retries are safe.** Queue handlers and event handlers can run twice; use the conditional writes and idempotency keys the interfaces define.
