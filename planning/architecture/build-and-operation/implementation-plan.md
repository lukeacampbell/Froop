# Build and Operation Implementation Plan

Owners: Ryan Fusco (coordinator), Graham Cohick, Luke Campbell. This is a shared area, so every owner must agree to changes to this plan.
Date: 2026-11-19, revised 2026-11-23. Phase: Architecture Planning. State: Draft.

This plan builds the design in `architecture.md`: decisions OPS-001 to OPS-012 and interfaces OPS-I01 to OPS-I05. OPS-001 to OPS-012 and OPS-I05 are Accepted as of 2026-11-21, and OPS-I01 to I04 as of 2026-11-23. OPS-013 (dev only) is Accepted as of 2026-12-06. Phase 2 begins only after a human confirms it under `planning/AGENTS.md`.

**What the statuses mean here.** `Planned` means everything the task depends on is Accepted. `Blocked` means a named decision or interface still needs agreement before the task can be built. It doesn't mean the task was tried and failed.

**Order.**
1. The repository (T01) and bootstrap (T02) come first, because every area's deploys depend on them.
2. Then modules and environments (T03), data resources (T04), images (T05), and CI (T06).
3. Then IAM and secrets (T07), observability (T08), and the budget (T09).
4. The manual steps (T10) are written down alongside T02 and done before the first demo.

**Tests.** Terraform changes are checked by `terraform validate` and `plan` in CI (T06). Each task's acceptance criteria are checked against a deployed dev environment in Phase 2. Cross-area flows belong to the Phase 3 test plans.

| Waiting on | Tasks it blocks |
|---|---|
| Luke Campbell accepting OPS-014 (signing key made by hand) | The signing-key step in T10 |

## Foundations

### OPS-T01: Set up the repository
Depends on: OPS-007, OPS-012
Acceptance criteria:
1. Top-level folders: `services/<name>/` (one per Lambda image), `libs/<name>/` (shared Python packages), `infra/` (Terraform), and `web/` (the dashboard).
2. Terraform's version is pinned to 1.10 or later in `infra/`, and Python's version is pinned for every service.
3. A README explains how to run the unit tests for one service, for one library, and for all of them.
4. Every folder in the Code Map of the repository's `AGENTS.md` gets a short `AGENTS.md` naming its area and owner, its tasks, the interfaces it provides and consumes, and a pointer to that area's `planning/architecture/<area>/AGENTS.md`. *(Added 2026-11-23 by Ryan Fusco and Graham Cohick; accepted by Luke Campbell on 2026-12-06 so each code owner and test command are discoverable.)*
Status: Done (2026-12-07). Criteria 1 to 3 are met, and `ci.yml` runs every folder's tests on `main` (OPS-T06). Criterion 4 is met: every Code Map folder that exists has an `AGENTS.md`. PR #95 added the last two, `.github/workflows/AGENTS.md` and `infra/envs/AGENTS.md`; CI passed on `main` at commit b108046, and OPS-T08 added `libs/froop_logging/AGENTS.md`. `services/dispatcher/` doesn't exist yet and gets its `AGENTS.md` when JDM-T10 creates it. Tests: `scripts/test_repo_layout.py` (`test_criterion_1_top_level_folders`, `test_criterion_2_terraform_pinned_to_1_10_or_later`, `test_criterion_2_python_pinned_for_every_service`, `test_criterion_3_readme_explains_how_to_run_tests`, `test_criterion_4_every_existing_code_map_folder_has_an_agents_md`).

### OPS-T02: Bootstrap the AWS account
Depends on: OPS-T01, OPS-001, OPS-004, OPS-005, OPS-006
Acceptance criteria:
1. A bootstrap configuration, run once by hand, creates the Terraform state bucket (versioned and encrypted, with native lockfile locking), the GitHub OIDC provider (*the account already has one for `token.actions.githubusercontent.com` from an earlier course; an account can hold only one per URL, so bootstrap reads it with a data source or imports it rather than creating it*), a deploy role, a read-only plan role, and seven ECR repositories (`api`, `scraper`, `renderer`, `parser`, `matcher`, `notifier`, `dispatcher`).
2. Each ECR repository has a lifecycle policy that keeps the last 10 images.
3. Everything is in `us-east-1`.
4. Running bootstrap a second time changes nothing.
5. Two people applying at the same time can't corrupt the state. A test confirms the second apply waits or fails on the lock.
Status: Done (2026-12-07). Applied 2026-12-03 by Ryan Fusco's agent at Ryan's go-ahead, with the state moved into the state bucket (`froop/bootstrap/terraform.tfstate`; `backend.tf` committed), and re-applied for the OIDC trust fix (PR #78). Checked read-only 2026-12-07: criterion 1, the state bucket, the existing OIDC provider read by a data source, `froop-github-deploy` (trusts `main` through the `froop-dev` environment) and `froop-github-plan` (trusts pull requests), and the seven `froop-*` ECR repositories (immutable tags); criterion 2, each repository's lifecycle policy keeps 10 images; criterion 3, all in `us-east-1`; criterion 4, a second plan showed no changes; criterion 5, `check_lock.sh infra/bootstrap` ran two plans at once and the second failed with "Error acquiring the state lock". `tests/bootstrap.tftest.hcl` passes in CI on `main` (`ci.yml`'s Terraform job), and deploys through these roles succeed (Deploy run 47729581038 and later).

### OPS-T03: Terraform modules and environments
Depends on: OPS-T02, SYS-Q03, OPS-011, OPS-002, OPS-006, OPS-009, OPS-010
Acceptance criteria:
1. **Five modules:**
   - `data`: the table and buckets
   - `ingestion`: dispatcher, scraper, Matcher, and their queues
   - `resumes`: parser, Renderer, Notifier, and the digest schedules
   - `app`: Cognito, API Gateway, the API, and CloudFront
   - `ops`: the dashboard, alarms, SNS, and the budget

   This task creates each module's skeleton (inputs, outputs, and conventions). Each area fills its own module in its own tasks: EB-T07 and DEL-T07 (`resumes`), WEB-T02 to WEB-T04 (`app`), JDM-T10 (`ingestion`).
2. Only `envs/dev` exists (OPS-013). The modules stay environment-agnostic, so a prod environment could be added later with its own `tfvars`.
3. Every setting is a variable in the environment's `tfvars`, with no code change needed:
   - the cost caps (`cost_cap_user_per_hour`, `cost_cap_platform_per_hour`, `cost_cap_platform_per_day`)
   - the budget (`monthly_budget_usd`, `budget_alert_percents`)
   - the Bedrock model for each task
   - the sign-up switch and CORS origins (from `web-app-and-api`)
   - log retention, ECR retention, API throttling, and the SES sender address (OPS-015, once Accepted)
   - the parser's leftover limits: `PARSER_MAX_LEFTOVER_SECTIONS`, `PARSER_MAX_SECTION_CHARS`, `PARSER_MAX_OUTPUT_TOKENS`, `PARSER_BEDROCK_TIMEOUT_SECONDS` (EB-024)
   - the parser Lambda's timeout, memory, and asynchronous retry attempts (EB-025)
4. Each module exposes the names its services need (the table, buckets, queues, and secret ARN) as outputs, passed to Lambdas as environment variables (OPS-I01).
Status: Done (2026-12-07). Dev deploys from it through `deploy.yml` (Deploy run 47729581038 and every later push to `main`), and the Terraform tests for every module and `envs/dev` pass in CI on `main`. Criterion 1: the five modules exist (`data`, `ingestion`, `resumes`, `app`, `ops`) plus the shared `lambda_role`. Criterion 2: only `envs/dev` (OPS-013). Criterion 3: every listed setting is a dev variable (`variables.tf`, `terraform.tfvars.example`); dev's real values come from the `TF_VARS_JSON` repository variable (tracker AWS-15). Criterion 4: outputs carry the table, buckets, queue and secret ARN into the Lambdas' environment; `froop-dev-api` and `froop-dev-scraper` run with them. Not part of this task but still open in `envs/dev`: `module.resumes` is composed only once a render queue exists, which waits on OPS-Q14 and JDM-T10 (Luke Campbell; tracker AWS-20, AWS-33), so the parser, Renderer and Notifier aren't deployed yet (EB-T07, DEL-T07).

### OPS-T04: Data resources
Depends on: OPS-T03, DB-T01, OPS-I02, EB-018, DEL-007
Acceptance criteria:
1. The DynamoDB table is created exactly as DB-T01 defines it, including GSI1 to GSI3, TTL, and on-demand capacity.
2. **Uploads bucket:** private, accepts presigned POST uploads from the dashboard's origin, and sends object-created events for `uploads/` to the parser.
3. **Resumes bucket:** private, with no expiry rule. An optional move to Standard-IA after 30 days is allowed. Served only through CloudFront OAC.
4. **Static-site bucket:** private, served only through CloudFront.
5. Public access is blocked on all three buckets.
6. The table has deletion protection on (OPS-015, once Accepted).
Status: Done (2026-12-08). Criterion 2's last part is in place: checked read-only on dev, the uploads bucket notifies `froop-dev-parser` on `s3:ObjectCreated:*` for `uploads/*.tex` (EB-T07, applied by `module.resumes`, AWS-33), and the parser marked a live upload `parsed` (AWS-38). Criteria 1 and 3 to 6 were already checked (below). Checked by Ryan Fusco's agent. Previously: In Progress (checked 2026-12-07; deployed by Deploy run 47729581038). Checked read-only on dev: criterion 1, table `froop-dev` matches `table.json` (keys, GSI1 to GSI3 with their projections, TTL on `expiresAt`, on-demand); criterion 3, the resumes bucket is private with no lifecycle rule and is read only by CloudFront through OAC (`AWS:SourceArn` condition); criterion 4, the static-site bucket likewise; criterion 5, all four public access block settings are on for all three buckets; criterion 6, deletion protection is on. Point-in-time recovery is off, as OPS-009 allows. `tests/data.tftest.hcl` passes in CI on `main`. **What remains, criterion 2:** the uploads bucket accepts presigned POSTs from the dashboard's origin (CORS allows POST from the CloudFront origin and localhost) and is TLS-only, but it has no object-created notification to the parser, because the parser isn't deployed. That notification is EB-T07's (Ryan Fusco, `infra/modules/resumes/parser.tf`), and `module.resumes` waits on the render queue (OPS-Q14, JDM-T10, Luke Campbell; tracker AWS-20, AWS-33). It's Done when the parser is deployed and the uploads bucket shows the `uploads/` event.
Note (2026-12-03, Accepted by all three owners; Accepted by: Ryan Fusco (2026-12-06), Graham Cohick (2026-12-06), checked against `infra/modules/data/buckets.tf` and `infra/modules/app/cloudfront.tf`, where only the uploads bucket has its policy in `data`; Luke Campbell accepts (2026-12-06) so each bucket has a single policy writer): WEB-T04 (PR #31, merged) gives the static-site and resumes buckets their bucket policies in `infra/modules/app/cloudfront.tf`, because each policy names the CloudFront distribution that may read the bucket. A bucket has only one policy, so the `data` module must not set a bucket policy on those two buckets. If OPS-T04 needs a statement there (for example, denying requests without TLS), add it to WEB-T04's policies with Graham Cohick rather than writing a second policy. The uploads bucket isn't affected. Criteria 3 to 5 still belong to OPS-T04: the private buckets, the OAC-only access that WEB-T04's policies complete, and Block Public Access.

### OPS-T05: Images and the deployment contract
Depends on: OPS-T01, OPS-T02, OPS-003, OPS-004, OPS-011, OPS-I01
Acceptance criteria:
1. A shared base image (Python plus `libs/`) is built first. Each function's image adds only its own code and dependencies.
2. The `scraper` image has no browser. The `renderer` image is the only one with TeX.
3. Each image declares its handler entry point and reads all configuration from environment variables. A missing variable makes the function fail at start-up with a clear message.
4. Images are tagged with the commit SHA.
Status: Done (2026-12-08). The one open item, a `dispatcher` Dockerfile, no longer applies: JDM-T04 is Superseded (JDM-013, OPS-I05; #123), and no dispatcher Lambda exists. Every deployed Lambda (`api`, `scraper`, `parser`, `renderer`, `notifier`, `matcher`) builds from its image through `deploy.yml` (latest: Deploy run 48177622946, 2026-12-08, all jobs green). Previously: In Progress (2026-12-06; merged to `main` in PR #57, then fixed in PR #89 to build single-manifest images Lambda accepts. Checked 2026-12-07: Deploy run 47729581038 built and pushed `api`, `scraper`, `parser`, `renderer` and `notifier`, and dev runs `api` and `scraper`. The `matcher` Dockerfile was added by JDM-T10 in PR #118 and its image deployed 2026-12-07 (tracker AWS-27). Still open: the `dispatcher` Dockerfile, which waits on JDM-T04 (Blocked)). Original notes: Criterion 1: `libs/froop_runtime/Dockerfile` is the shared base (the Lambda Python 3.12 image, a pinned `boto3`, and `froop_keys`, `froop_budget`, and `experience_bank`, with tests and fixtures removed); `scripts/build_images.py` builds it first and passes it to each function's Dockerfile as `BASE_IMAGE`. The `api`, `scraper`, `parser`, `notifier`, and `renderer` Dockerfiles now start `FROM ${BASE_IMAGE}` and add only their own code and requirements (each Dockerfile is an area's own file, so each change is small: the `COPY libs/...` lines went, `ARG BASE_IMAGE` and `FROM ${BASE_IMAGE}` came, and so did an `ENV FROOP_REQUIRED_ENV` line; the renderer's TeX stage is untouched). Luke Campbell's `discovery.yml` also changes, by two `docker build` lines and one `paths` entry only: it builds the scraper image by hand, so it now builds the base image first (`froop-base:local`, the default `BASE_IMAGE`). Criterion 2: tested from the Dockerfiles (no browser anywhere; TeX only in `renderer`). Criterion 3: each Dockerfile's `CMD` is its handler entry point, and `ENV FROOP_REQUIRED_ENV` lists the variables it can't run without; the base image's `ENTRYPOINT` (`entrypoint.sh`) runs `python -m froop_runtime` first, which exits 1 naming the missing variables (empty counts as missing) before the Lambda runtime starts. A test checks that Terraform sets every listed variable in the function's module. Criterion 4: `build_images.py` tags `froop-<name>:<full 40-character SHA>` and refuses anything else; the repositories are `IMMUTABLE`, so `deploy.yml` (OPS-T06) must skip an image whose tag already exists. Tests: `libs/froop_runtime/test_runtime.py` and `scripts/test_build_images.py`. Not done: `matcher` and `dispatcher` have no Dockerfile yet (JDM-T10; each starts `FROM ${BASE_IMAGE}` the same way and sets `FROOP_REQUIRED_ENV`), and no image was built where this was written (Docker's engine wasn't running), so the first CI image build is the real check of the Dockerfiles (PR #57 alone has no job that builds them except `discovery.yml`'s scraper build; the `images` job in OPS-T06, PR #61, builds the changed ones on every pull request). It's Done when CI builds every image and dev deploys them.

### OPS-T06: CI and deployment workflows
Depends on: OPS-T01, OPS-T02, OPS-T05, OPS-005, OPS-012
Acceptance criteria:
1. **`ci.yml` (every pull request):** linting; unit tests for the services, `libs/`, and `web/` that changed; and `terraform fmt -check`, `validate`, and `plan` for dev with the read-only role.
2. **`deploy.yml` (push to `main`):**
   - unit tests
   - build and push the changed images
   - `terraform apply` for dev
   - build the dashboard with dev's settings, upload it, and invalidate CloudFront
3. Both workflows authenticate through OIDC only. No AWS keys are stored in GitHub.
4. Pull requests to `main` require `ci.yml` to pass.
5. Unit tests need no AWS account and no Docker service: AWS calls are faked with `moto` (DB-T03).
Status: Done (2026-12-09, verified by Luke Campbell; rechecked through the GitHub API by Ryan Fusco's agent). The active Protect main ruleset requires the eight CI jobs, completing criterion 4. Previously recorded evidence (merged to `main` in PR #61, with follow-up fixes in PRs #78 (OIDC trust), #80 and #89. Checked 2026-12-07: Deploy run 47729581038 passed every job, so `deploy.yml` has deployed dev. Only criterion 4, the required check on `main`, is left, and it's Luke Campbell's repository setting). Original notes: `ci.yml` has run every folder's unit tests on pull requests and pushes to `main` since 2026-12-02 (criterion 5). **Built in the PR:** Criterion 1: `ci.yml` now also has `lint` (`ruff check`, for the errors that break code only, rules in `pyproject.toml`; and `terraform fmt -check`), `web` (lint, type check, tests, and build when the dashboard, API or CI workflow changes), `terraform` (`validate` and `terraform test` for bootstrap, every module, and `envs/dev`), `terraform-plan` (pull requests from this repository only: dev's plan with the read-only role through OIDC, taking no lock and applying nothing; skipped with a notice until `AWS_PLAN_ROLE_ARN` and the other variables are set), `images` (builds the changed images and checks each stops at start-up with the missing-variable message), and `renderer-tex-tests` (builds the renderer image, checks its start-up message, and runs `services/renderer`'s tests inside it, where `pdflatex` exists; it fails if a test is skipped for want of TeX; this is the CI job DEL-T01 to DEL-T03 wait on). The TeX install in `services/renderer/Dockerfile` once hung on a CTAN mirror, so it now tries pinned mirrors in order, with timeouts and a bounded retry (`install-texlive.sh`; Ryan Fusco owns the Renderer and authorised the change). Criterion 2: `deploy.yml` (push to `main` only; dev only, OPS-013) calls `ci.yml` (so a deploy also builds the changed images once for the check, then `images` builds and pushes them), then `images` (builds and pushes only the changed images, plus any repository with no image, skipping a tag already pushed because the repositories are immutable), `terraform` (every image by digest from `scripts/ci_images.py`: the one tagged with the commit SHA, else, for an unchanged function, the image built at the nearest earlier commit on `main`, found by exact tag lookups and never by listing the repository, so a delayed rerun of an older commit pins that commit's images, looking back 200 commits on the first-parent line, and `digests` exits 1 naming any function whose repository has images but none in that range, rather than leave it out of the plan; then plan, `scripts/check_plan.py`, apply), and `dashboard` (builds with dev's outputs, `aws s3 sync`, CloudFront invalidation; skipped until the app module exists). Criterion 3: both use OIDC only, `deploy.yml`'s jobs through the `froop-dev` environment and the plan job with no environment (the plan role trusts pull requests), and a test checks that no workflow uses a secret or an access key. Criterion 5: the `unit-tests` job uses no AWS or Docker. Tests: `scripts/test_workflows.py`, `scripts/test_ci_images.py`. **Overlap with WEB-T16 (Graham Cohick's task, now `In Progress`):** `deploy.yml`'s `dashboard` job covers WEB-T16 criterion 2 (build with dev's Terraform outputs, upload, invalidate) and criterion 5 (OIDC only), and `ci.yml`'s `web` job covers the type check, test, and build parts of criterion 1. It does not cover: criterion 1's lint (the dashboard has no lint script) or its "can't be merged" part (a required check, criterion 4 here); criterion 3 (checking the served version); criterion 4 (no prod workflow exists, OPS-013; WEB-Q09). Criterion 6 (the OpenAPI types check) is covered by `.github/workflows/api-types.yml`, merged in PR #66; this PR doesn't duplicate it, and `ci.yml`'s `web` job doesn't generate types. **Not done, and for whom:** criterion 4, making `ci.yml` a required check on `main` (Luke Campbell's repository setting, with OPS-T13); the repository variables in `infra/bootstrap/README.md`, including the new `AWS_PLAN_ROLE_ARN` and an optional `TF_VARS_JSON` (they must be repository variables, since the plan job runs in no environment) and the `froop-dev` environment (Luke Campbell, as repository owner); a first real run, because none of the workflows has run on GitHub with AWS, so the first pull request and the first push to `main` are the real tests; and, until OPS-Q14 is answered, `TF_VARS_JSON` has to carry `render_queue`, or the `resumes` module isn't planned. `discovery.yml` (Luke Campbell's, JDM-T12) also applies dev by hand with the same state and its lock, and builds its own scraper image tagged differently; it should move to this workflow's images once the group agrees. `ruff` is a new dev dependency, pinned (`ruff==0.17.6` in `requirements-dev.txt`, which `ci.yml` reads), and needs the owners' confirmation. It's Done when the required check is set and dev has deployed from `deploy.yml`.

## Security, observability, and cost

### OPS-T07: IAM roles and the signing-key secret
Depends on: OPS-T03, OPS-I03
Acceptance criteria:
1. A reusable role pattern gives each Lambda its own role, with permissions listed per resource ARN.
2. The CloudFront signing key is stored in Secrets Manager. Only the `api` and `notifier` roles can read it.
3. A check in CI fails if any role uses `"Resource": "*"` for data access.
4. No secret appears in the repository, in CI settings, or in Terraform output.
Status: Done (2026-12-07). Deployed to dev by Deploy run 47729581038, and checked read-only: criterion 1, `froop-dev-api` and `froop-dev-scraper` each have their own role and log group, the `froop-boundary` permissions boundary, and statements scoped to resource ARNs (table and index, bucket prefixes, queue, user pool, secret); criterion 2, the signing-key secret holds the private key matching `infra/envs/dev/signing_public_key.pem`, and its resource policy denies `GetSecretValue` to every principal except the `froop-dev-api` and `froop-dev-notifier` roles; criterion 3, `scripts/check_iam.py` and its tests run in `ci.yml` and pass on `main`; criterion 4, the key was stored outside Terraform, no `aws_secretsmanager_secret_version` exists in Terraform, the outputs carry only the secret's ARN, and no workflow uses a secret or access key (`scripts/test_workflows.py`). `infra/modules/lambda_role/` is ready for the Matcher and later functions.

### OPS-T08: Logging, metrics, dashboard, and alarms
Depends on: OPS-T03, OPS-I04
Acceptance criteria:
1. A small shared logging helper in `libs/` writes JSON logs with the service, the environment, a request ID, and `sourceId`, `postingKey`, `sub`, or `docId` where relevant. A test confirms it drops tokens, email addresses, and resume text.
2. Metrics are emitted in EMF: postings found, matches, PDFs rendered, emails sent, Bedrock spend per hour, deferred work, and invalid ranking output.
3. A CloudWatch dashboard shows these next to queue depth and Lambda errors.
4. **Alarms**, all going to the team's SNS topic by email:
   - DLQ depth above 0
   - scrape errors
   - API 5xx
   - SES bounces
   - 80% of the hourly and daily Bedrock caps
Status: Done (2026-12-08). Criterion 2's last part is met: the scraper, Matcher and budget package emit their metrics and logs through `froop_logging` (#120, OPS-Q15 Accepted 2026-12-08), after the parser, Renderer, Notifier and API (#93). No dispatcher exists (JDM-T04 Superseded). CI passes on `main`. Previously: In Progress (2026-12-07). The helper, dashboard and alarms are merged to `main` in PR #88 (CI passed on `main` at 22a404e) and applied to dev by Deploy run 47906073571, which created the `froop-dev` dashboard and the hourly and daily Bedrock cap alarms. Criterion 1: `libs/froop_logging` (`Logger`): one JSON line per call with `service`, `environment` (`FROOP_ENVIRONMENT`, or from the `froop-<env>-` function name), `requestId` (from the Lambda context), and bound `sourceId`, `postingKey`, `sub`, `docId`; it drops fields named for tokens, email addresses, resume text, job descriptions, and prompts (also nested), masks email addresses, JWTs, bearer tokens, and signed-URL secrets in every string, cuts strings to 200 characters, and logs an error's type and file:line only, never its message (a message can quote resume text); it counts dropped fields in `droppedFields`, turns NaN and infinity into strings, and `emit_metric` refuses `sub`, `postingKey`, `docId`, and `sourceId` as dimension names and non-finite values. Criterion 2: `emit_metric` writes EMF for the seven standard metrics (`METRICS`), each with a fixed namespace and unit and always published without dimensions. Criterion 3: `infra/modules/ops/dashboard.tf` adds the `froop-dev` dashboard (the seven metrics, Bedrock spend against the hourly cap, and queue depth, Lambda errors, and API 5xx found by name prefix). Criterion 4: the same file adds alarms at `bedrock_alarm_percent` (80) of the hourly and daily platform caps, which dev passes as `bedrock_caps_micro_usd`; the DLQ, scrape-error, API 5xx, and SES bounce alarms already exist in the modules that own those resources (OPS-I01) and notify the alarm topic. Tests: `libs/froop_logging/test_logging.py` (criteria 1 and 2), `infra/modules/ops/tests/dashboard.tftest.hcl` (criteria 3 and 4), `scripts/test_observability.py` (the dashboard matches the helper's metrics; each listed alarm exists and notifies the topic). What remains: services adopt the helper and emit the metrics (criterion 2). The parser, Renderer, Notifier and API moved onto the helper in PR #93 (merged 2026-12-07 as e9336b2), and the dispatcher, scraper and Matcher (Luke Campbell) under OPS-Q15, which is still Proposed.

### OPS-T09: The monthly budget alert
Depends on: OPS-T03, OPS-009
Acceptance criteria:
1. An AWS Budgets cost budget of `monthly_budget_usd` (default: $50) alerts at the `budget_alert_percents` (default: 50, 80, and 100 percent of actual spend) and at 100 percent of forecast spend.
2. Alerts go to the team's SNS topic.
3. Changing the amount means editing `tfvars` and applying, with no code change.
Status: Done (2026-12-07). Merged to `main` in PR #83 (CI passed on `main` at 7d0997d) and applied to dev by Deploy run 47896991395, after the account owner approved it. Every alarm address confirmed its SNS subscription (AWS-11). `infra/modules/ops` adds `aws_budgets_budget.monthly` (`froop-dev-monthly`, a COST budget of `monthly_budget_usd`), one ACTUAL notification per `budget_alert_percents` entry and a FORECASTED one at 100 percent, all to the alarm topic (criteria 1 and 2). The topic gets a policy that keeps the account's default statement and lets `budgets.amazonaws.com` publish for this account only (`aws:SourceAccount`). Dev already passes both variables (criterion 3); the module rejects a budget of 0 or less and more than four or repeated percentages (Budgets allows five notifications, and the forecast takes one). Tests: `infra/modules/ops/tests/budget.tftest.hcl` (6 runs, mocked provider). The deploy role already allows `budgets:*` on `budget/froop-*`.

### OPS-T10: Document and do the manual steps
Depends on: OPS-T02, OPS-006, OPS-008
Acceptance criteria:
1. A runbook in `infra/` lists every step outside Terraform, in order:
   - run bootstrap
   - enable Bedrock model access in `us-east-1`
   - verify the SES sender address and the team's and the demo's email addresses in the SES sandbox
   - run the catalog seed script
   - before the first deploy: create the CloudFront signing key pair and commit its public half; after the first deploy: store the private half in the secret Terraform created, then delete the local copy (OPS-014, once Accepted)
   - redrive a DLQ
2. A teammate following the runbook from a fresh clone gets a working dev environment.
3. The runbook says how to delete a student's data by hand (WEB-012, SYS-Q05).
Status: In Progress (2026-12-07; runbook `infra/RUNBOOK.md` merged to `main` in PR #81, with a convention test in `scripts/test_infra_conventions.py`). Criterion 2, a teammate following it from a fresh clone, is still open (tracker AWS-12). The manual steps are tracked in `aws-deploy-tracker.md`, and the README's Project status view summarizes them.
Companion: `aws-deploy-tracker.md` is the living status checklist for these steps and the rest of the AWS deploy (statuses and evidence per step). The runbook says how; the tracker says where we are. The `aws-deploy-tracker` subagent (`.claude/agents/aws-deploy-tracker.md`, proposed in a draft PR for OPS-T10) keeps it current.

## AWS account (Proposed, 2026-11-23)

These tasks come from brainstorming what the account holder has to do (OPS-Q12: Froop runs in Ryan Fusco's account). They are Proposed until every owner agrees, and the instructor meeting (MQ-2026-11-19-01) may still change which account is used. Choices marked *Rec* are recommendations, not decisions.

### OPS-T11: Set up the AWS account and access
Depends on: OPS-Q12
Acceptance criteria:
1. **Account hygiene:** the root user has MFA and no access keys; alternate contacts are set; billing alerts, Cost Explorer, and cost anomaly detection are on; account-level S3 Block Public Access is on; the default CloudTrail management-events trail is kept. GuardDuty is not turned on (it's paid after a trial).
2. **Credits and free tier:** the account's credits and free-tier terms are checked, including whether they cover Bedrock, and the result is written in the runbook.
3. **Teammate access:** IAM users, one each for Graham Cohick (`graham-cohick`) and Luke Campbell (`luke-campbell`), in the group `froop-developers`. *(Changed 2026-12-02 by Ryan Fusco from IAM Identity Center: giving Identity Center users access to an AWS account needs AWS Organizations, which is more setup than three people need.)*
   - **Sign-in:** console password, and the CLI through `aws login` (AWS CLI 2.32 or later), which uses the console sign-in. No access keys: the group's policy denies creating them.
   - **MFA optional (changed 2026-12-02, Ryan Fusco):** MFA isn't required for teammates. Version 2 of `froop-require-mfa-self-manage` dropped the deny-without-MFA statement and keeps self-service passwords and MFA, and the ban on access keys. Version 1 is kept, so the requirement can be restored.
   - **Permissions:** `ReadOnlyAccess`, `SignInLocalDevelopmentAccess`, and `froop-developer-actions` (invoke `froop-*` Lambdas, redrive `froop-*` queues, query logs). Deploys still go through CI only (criterion 4).
   - **The account holder:** Ryan Fusco's existing admin user gets MFA, and its CLI moves from an access key to `aws login`.
4. **Deploys go through CI only.** Nobody applies Terraform to dev from a laptop, except the one-time bootstrap (OPS-T02).
5. **CI trust:** the GitHub OIDC provider's deploy role trusts only `lukeacampbell/Froop` on `main`, and the read-only plan role trusts only that repository's pull requests. Both also accept the same repository's immutable OIDC subject form (`repo:<owner>@<id>/<repo>@<id>:...`), which GitHub sends for this repository (PR #78, 2026-12-07). Luke Campbell, as the repository's owner, adds the role ARNs as repository variables and turns on branch protection for `main`.
6. **Deploy role limits:** *Rec:* the deploy role can create IAM roles and policies only with names starting `froop-` and only with the `froop-boundary` permissions boundary, rather than full administrator access.
7. **Quotas checked early:** Lambda concurrent executions (new accounts often start at 10, which breaks reserved concurrency and SQS scaling; request an increase if so) and Bedrock tokens per minute for the configured models.
8. **Manual service setup:** Bedrock model access in `us-east-1` (Anthropic models may need a one-time use-case form) for the parser's model (Amazon Nova Micro, EB-024 as amended 2026-12-03; Amazon models need no use-case form) and the Matcher's model, with each one's model ID and price per token written in the runbook, and the SES sender and demo recipients verified (OPS-008, OPS-015).
9. **Data responsibility:** the account holder receives data-deletion requests and follows the runbook's manual deletion steps (WEB-012).
Status: Done (2026-12-07, Ryan Fusco as account holder). Follow-up 2026-12-07 (PR on branch `OPS-T11-boundary-scan`): `froop-boundary` gains `dynamodb:Scan` (the JDM-T10 recovery sweep) and `bedrock:CountTokens` (JDM-T06), found in review of PR #101; Ryan Fusco's agent applied it to dev at Ryan's go-ahead on 2026-12-07 from this branch (1 in-place change; a second plan showed no changes; tracker AWS-26). Every criterion is met except criterion 1's root-user MFA, which is not enabled: Ryan Fusco chose to skip it (tracker AWS-01) and marked the task Done anyway. That waiver is his alone, not agreed by the other owners. Earlier notes: In Progress (2026-12-02; account setup only, which is not application code, so it starts before Phase 2). Progress 2026-12-03: criteria 5 and 6 are written as code in `infra/bootstrap/` (OPS-T02), and its `README.md` lists the remaining manual steps (criteria 2, 7, 8, and the `froop-dev` GitHub environment). Checked 2026-12-03 (read-only): the GitHub OIDC provider exists; Lambda concurrent executions is 1,000 (the increase request was granted). Criterion 8, model choice: Ryan chose the cheapest suitable Bedrock model rather than Anthropic's. Amazon Nova Micro (`us.amazon.nova-micro-v1:0`, inference profile) is AVAILABLE and AUTHORIZED for the account with no subscription or form, and supports Converse with a forced tool (EB-024). Its us-east-1 price (AWS Price List, 2026-12-03): $0.035 per million input tokens and $0.14 per million output tokens. Gemma 3 4B is slightly cheaper on output, but its tool-choice support on Converse isn't confirmed. Update 2026-12-07: the `froop-dev` GitHub environment exists (main-only branch policy), and the Matcher's model is Nova Micro (`us.amazon.nova-micro-v1:0`, Ryan Fusco's decision; see the deploy tracker, AWS-06). Criterion 2 checked 2026-12-07: the account is on the AWS free plan with about $199.84 of credits left until 2027-03-02, and the credits have offset all spend so far; Bedrock coverage shows after the first parse (tracker AWS-04). Still open: criterion 1's root MFA, which Ryan Fusco chose to skip (tracker AWS-01); either add it or amend criterion 1 with all three owners' agreement.
- **Done (2026-12-02):**
  - the `froop-developers` group and its two policies
  - an account password policy: at least 14 characters, all four character types, and no reuse of the last 5
  - users `graham-cohick` and `luke-campbell`, each with a temporary password that must be changed at first sign-in
  - a request to raise Lambda concurrent executions from 10 to 1000 (criterion 7; pending with AWS)
  - an earlier course's resources in the account are switched off: its CI user's access key is inactive, and its Lambda can't run (reserved concurrency 0). Nothing was deleted.
- **Next:**
  - MFA on the admin user, then its CLI moves to `aws login` and its access key is deactivated
  - S3 account-level Block Public Access
  - the credits check (criterion 2)
  - Bedrock model access (criterion 8)
Accepted by: Ryan Fusco (2026-12-06), as account holder. Accepted by: Graham Cohick (2026-12-06), including IAM user access (criterion 3) and CI-only deploys (criterion 4). Accepted by: Luke Campbell (2026-12-06). All three owners have accepted the plan.

### OPS-T12: Tear down after the course
Depends on: OPS-T11
Acceptance criteria:
1. A teardown date is set (*Rec:* one week after grades are posted).
2. The runbook lists, in order: `terraform destroy` for dev; delete the ECR images and repositories, the state bucket, the signing-key secret, and the SES identities; remove teammates' IAM user and group access and the GitHub OIDC roles.
3. A check one billing cycle later confirms the bill is $0.
Status: Blocked on completion of OPS-T11 and the end of the course.
Prepared checklist (2026-12-07, Ryan Fusco; follows criterion 2's order, with dev's names):
1. Set `schedule_enabled` and `digest_schedules_enabled` to false and let a deploy apply it, so nothing runs during teardown.
2. Empty the `uploads`, `resumes` and `static-site` buckets, then run `terraform destroy` in `infra/envs/dev` (the account holder, with the state bucket still present).
3. Delete every image and the 7 `froop-*` ECR repositories, the signing-key secret if destroy left it (Secrets Manager keeps it for its recovery window; use `--force-delete-without-recovery`), and the SES identities.
4. Remove `graham-cohick` and `luke-campbell`, the `froop-dev` group and its policies, the GitHub OIDC roles (`froop-github-deploy`, `froop-github-plan`) and the OIDC provider (`infra/bootstrap`).
5. Empty and delete the state bucket last.
6. In GitHub: delete the `froop-dev` environment and the repository variables (`TF_VARS_JSON`, role ARNs).
7. One billing cycle later, confirm the bill is $0 (criterion 3). The account is on the AWS free plan, which ends 2027-03-02. After that the account closes unless it's upgraded, so tear down before then.
Accepted by: Ryan Fusco (2026-12-06). Accepted by: Graham Cohick (2026-12-06). Accepted by: Luke Campbell (2026-12-06).

## Repository workflow (Proposed, 2026-11-30)

### OPS-T13: Set up the git workflow
Depends on: OPS-016
Acceptance criteria:
1. `.github/pull_request_template.md` asks for the task ID, each acceptance criterion with its test, the interfaces and other areas touched, the planning docs updated, the cost, deploy, and AWS-account impact, and AI usage.
2. `.github/CODEOWNERS` gives every folder in the root `AGENTS.md` Code Map, and every `planning/architecture/<area>/` folder, to its owner. Shared folders list all three owners, with each person's real GitHub login.
3. Branch protection on `main` (Luke Campbell applies it, as the repository owner): force pushes and deletion are blocked, and the rules apply to administrators too. "Require a pull request" stays off, because GitHub can't limit it to code paths and planning is committed directly (OPS-016 amendment).
4. A workflow runs on every push to `main`. If the push changes a code path (`services/`, `libs/`, `web/`, `infra/`, `.github/`) and the commit didn't come from a merged pull request, the workflow fails and names the commit. The owners then review that change after the fact.
5. Repository settings allow only squash merging, use the PR title as the default commit message, and delete head branches automatically.
6. The root `AGENTS.md` has a "Git workflow" section that matches OPS-016.
7. Checks: a test PR that touches another owner's folder requests that owner's review; a direct push that changes `planning/` raises no failure; and a direct push that changes `services/` fails the workflow in criterion 4. For shared folders, GitHub requests all three owners, and the person merging checks that all three approved.
Status: In Progress (2026-12-09). Main requires PRs including planning edits, squash merges and eight CI jobs, with deletion and force pushes blocked and no bypass actors. Reconcile criteria 3 and 7 with that planning workflow. Criterion 5 still differs from repository-wide settings: merge and rebase enabled, COMMIT_OR_PR_TITLE, automatic branch deletion off.

## Test automation (Proposed, 2026-12-07)

These tasks come from the Phase 3 test plans in `planning/testing/` (`AGENTS.md` there explains the layers). All six were `Planned` on 2026-12-08 (accepted by all three owners) and are counted in the README; see each task's status. Order for the demo: OPS-T14, OPS-T15, OPS-T16, OPS-T17; after the demo: OPS-T18, OPS-T19. Where the code goes (for example `scripts/smoke/` or a `tests/` folder) is decided when the task is `Planned`, and it must be added to the Code Map then.

### OPS-T14: Scripted live smoke run for dev (AWS-38 to AWS-43)
Depends on: WEB-T02, WEB-T06, EB-T07, JDM-T10 (the Matcher deployed), DEL-T07
Acceptance criteria:
1. One command runs the end-to-end flow in `system-test-plan.md` (`SYS-TC-02` to `SYS-TC-11`) on dev and prints a pass or fail line per step, with no resume text, emails, tokens, or account IDs.
2. It creates a throwaway Cognito user with a one-time password that exists only in memory, and deletes the user at the end, even when a step fails. No test credential is kept in the repository, in CI settings, or in logs. How the script signs in (admin flow on the app client, or the hosted-UI code flow used for AWS-37) is agreed with Graham Cohick first.
3. It uses a synthetic resume (EB-T08) and sends email only to the verified sandbox address, read at run time from a `froop-dev` environment variable.
4. It does the two `matcher_recovery` invokes (`SYS-TC-04`) and checks the render message, the PDF page count, the signed link, one send in the delivery state, bank deletion, and one DLQ redrive.
5. Before starting, it reads the Bedrock hourly and daily caps and stops if the headroom is below a configured amount. It never sets `schedule_enabled` or `digest_schedules_enabled`.
6. Afterwards no item or object remains under the test user's `sub` except items with a TTL; the run fails otherwise.
7. Unit tests run the script against moto and fakes with no AWS, network, or Docker (OPS-T06 criterion 5).
Sign-in method (criterion 2): the hosted-UI code flow with PKCE used for AWS-37. Agreed by: Graham Cohick (2026-12-08).
Status: Done (2026-12-08). Fix 2026-12-09 (branch `OPS-T14-redrive-retry`): a live run's redrive move task started before SQS counted the message and moved nothing, leaving it in `froop-dev-match-dlq` (removed by hand). The step now retries an empty move up to 3 times and removes its own message if it still fails (#135); the DLQ check waits up to 120 s for SQS's counts to settle after a redrive (#139). Merged in #132; CI passed on `main` at 6da5484. The live run on dev (23:13 UTC) passed every step it ran, including the JDM-T09 regeneration and one DLQ redrive, and left nothing under the throwaway student. Its daily-digest step was skipped on purpose (another student's pending matches share the window); the script's send check is unit-tested, and AWS-42 stays In progress until a live send. Previously: In Progress (2026-12-08; branch `OPS-T14-smoke-script`, built by Ryan Fusco's agent). `scripts/smoke_dev.py` runs the flow and `scripts/test_smoke_dev.py` covers criteria 1 to 7 against moto and fakes. The live run on dev is recorded in tracker rows AWS-38 to AWS-43. Done once merged and CI passes on `main`. Originally: Planned (2026-12-08). Proposed by Ryan Fusco's agent (2026-12-07). Accepted by: Graham Cohick (2026-12-08), Luke Campbell (2026-12-08, reported by Ryan Fusco).

### OPS-T15: Manual and after-deploy smoke workflow
Depends on: OPS-T14, OPS-T06
Acceptance criteria:
1. A workflow `smoke.yml` starts by `workflow_dispatch` and can be called after `deploy.yml` succeeds on `main`. It never runs on a pull request.
2. It uses GitHub OIDC with its own role in the dev environment (no stored keys), approved through the `froop-dev` environment. The role can act only on dev and only on what OPS-T14 needs, and `check_iam.py` passes for it.
3. It runs one at a time (a `concurrency` group) and has a job timeout.
4. After the smoke steps it runs the read-only `terraform plan` for dev and fails if it shows changes (`OPS-TC-12`).
5. It writes a run summary with the date and a result line per step, and no secrets; a person copies it to the tracker rows AWS-38 to AWS-43.
6. `scripts/test_workflows.py` covers the triggers, the permissions, and the absence of long-lived credentials.
Status: Done (2026-12-09). GitHub now requires rfusco to review deployments to froop-dev (AWS-13). The successful live smoke run is recorded below. 2026-12-09, Ryan Fusco's agent at Ryan's request: `infra/bootstrap` applied (role `froop-github-smoke`), `AWS_SMOKE_ROLE_ARN` and the `froop-dev` `SMOKE_EMAIL` set (AWS-51 Done). The first two live runs found and fixed: the role's `iam:*` deny blocked the plan's IAM reads (now IAM writes only), the redrive needed `sqs:SendMessage` on `froop-dev-match` (#137); a plan taken while a Deploy applied reported drift, so the job now first waits for any queued or running Deploy, in its own concurrency group (#140; #138 shared Deploy's group and let a pending smoke cancel a pending deploy, corrected by #140). Run 48212700931 (2026-12-09, by hand): every smoke step passed (the digest skipped, its window shared) and `PASS plan: dev has no drift`. Earlier: In Progress (2026-12-08; branch `OPS-T15-smoke-workflow`, done by Ryan Fusco's agent). `.github/workflows/smoke.yml` (by hand, or after a successful Deploy when `SMOKE_AFTER_DEPLOY` is true; never on a pull request; `froop-dev` environment; `concurrency`; 30-minute timeout; the read-only plan with `-detailed-exitcode` after the smoke steps; a dated PASS/FAIL summary) and the role `froop-github-smoke` in `infra/bootstrap` (trusts only the `froop-dev` environment; acts only on `froop-dev` resources; `check_iam.py` passes). Tests: `scripts/test_workflows.py` (`test_ops_t15_criterion_*`) and `infra/bootstrap/tests/bootstrap.tftest.hcl`. Done once OPS-T14 has merged, the bootstrap is re-applied and the variables are set (AWS-51), and one run passes. Previously: Planned (2026-12-08). Proposed by Ryan Fusco's agent (2026-12-07). Accepted by: Graham Cohick (2026-12-08), Luke Campbell (2026-12-08, reported by Ryan Fusco).

### OPS-T16: Realistic-size limits check
Depends on: JDM-T06, EB-T06
Acceptance criteria:
1. Synthetic postings sized like real Jobicy descriptions (short, typical, very long) and synthetic resumes of one, two and three pages are kept as fixtures, with no real company text or personal data, each under 1 MB (`JDM-TC-17`, `EB-TC-12`).
2. Offline tests run them through the Matcher's input builder and the parser, with CountTokens both working and denied, and read the limits from the same configuration the Lambdas read (`MATCHER_MAX_INPUT_TOKENS` and the output limit). No limit is hard-coded in a test.
3. A typical posting must not be rejected for size under the configured limits. A posting over the limit is rejected for the documented reason, and nothing is truncated.
4. A live variant (`SYS-TC-12`) reads the deployed limits and reports the rejection rate by reason. It is part of OPS-T14 and fails when the rate for typical postings is above a configured threshold. The dev defaults (8000 input, 1500 output) are being raised to 40000 and 4096 (pending); the checks follow the configured values.
Status: Done (2026-12-08; #128 and #133 merged, CI green on main, run live on dev). Criterion 1: synthetic postings sized from dev's 362 stored Jobicy descriptions (short 1.1 KB, typical 5.1 KB, very long 19.7 KB; dev's median is 5.5 KB and maximum 20.3 KB) in `services/matcher/fixtures/limits/`, and one-, two- and three-page Jake's-template resumes with the parser's banks in `libs/experience_bank/contracts/limits/` (`scripts/make_limits_fixtures.py` rebuilds them). Criteria 2 and 3: `services/matcher/test_limits_realistic.py` and `services/parser/test_limits_realistic.py` read the limits from `infra/envs/dev/variables.tf` (the Matcher's 48000 input and 4096 output, the parser object), with CountTokens working and denied. Every posting with every bank is ranked whole; the largest (very long posting, three-page bank) uses 41303 of 48000 under the byte fallback; an oversize posting parks as `ranking_input_too_large` and an oversize leftover is kept whole as `section_too_long`. Criterion 4: `scripts/limits_live.py` reads the deployed Matcher limits and reports the rate by reason; run read-only on dev 2026-12-08: 0 of 362 postings over the 48000 bound (with the two- and three-page banks), no recorded size rejections. The OPS-T14 smoke run calls it as its "postings fit the Matcher limits" step (#133): it reports counts only and fails the run when more than `SMOKE_SIZE_REJECTION_THRESHOLD` (default 5%) of stored postings are over the bound; run live 2026-12-08: 0 of 362 over. Previously: In Progress (2026-12-08; branch `OPS-T16-limits-check`, by Ryan Fusco's agent). Note: criterion 4's "being raised to 40000 and 4096 (pending)" is out of date; dev runs 48000 and 4096 since PR #119. Previously: Planned (2026-12-08). Proposed by Ryan Fusco's agent (2026-12-07). Accepted by: Graham Cohick (2026-12-08), Luke Campbell (2026-12-08, reported by Ryan Fusco).

### OPS-T17: Log privacy scan
Depends on: OPS-T08
Acceptance criteria:
1. For each Lambda handler, an offline test feeds canary text (resume phrase, posting phrase, email address, token-shaped string) through success and failure paths and fails if a canary appears in any log line (`EB-TC-14`, `DEL-TC-11`, `WEB-TC-14`).
2. A live check scans each Lambda's log group for a smoke run's time window for the same canaries (`SYS-TC-14`) and reports only counts and log group names.
3. The scan's own output holds no canary and no real address.
Status: Done (2026-12-08). Merged in #130 (Luke Campbell merged it); CI passed on `main` at e5db582. Offline canary tests for every Lambda pass with no leak, and the live 24-hour scan of dev's six log groups found 0 hits. Previously: In Progress (2026-12-08; branch `OPS-T17-log-privacy`, built by Ryan Fusco's agent). Criterion 1: a canary test per Lambda (`test_log_privacy*.py` in `services/parser`, `notifier`, `renderer`, `scraper` and `matcher`; the API's is WEB-TC-14's existing `test_request_handling.py::test_no_token_email_or_resume_text_in_logs`), using the canaries in `libs/froop_logging/testing.py`, with success and failure paths; no leak found. Criteria 2 and 3: `scripts/log_privacy_scan.py` and `scripts/test_log_privacy_scan.py`. Run live read-only over the 24 hours to 2026-12-08 23:00 UTC: 6 log groups, 2,664 events, 0 hits. Done once CI passes on `main`; the smoke-run window scan (SYS-TC-14) runs with OPS-T14. Originally: Planned (2026-12-08). Proposed by Ryan Fusco's agent (2026-12-07). Accepted by: Graham Cohick (2026-12-08), Luke Campbell (2026-12-08, reported by Ryan Fusco).

### OPS-T18: Test-plan coverage check
Depends on: none
Acceptance criteria:
1. A script reads each area's `implementation-plan.md` and the test plans in `planning/testing/`, and fails if a task or interface has no case that names it in `Covers:`.
2. It fails on duplicate case IDs, a `Status:` outside `Not Run | Pass | Fail`, and a `Pass` on a case whose covered task is not `Done`.
3. It runs in `scripts/` tests in CI.
Status: Done (2026-12-08). Merged in #125 (b11c9a9, Luke Campbell's approval); CI passed on `main` at b11c9a9, so `scripts/check_test_plan.py` now runs with the `scripts/` tests. Previously: In Progress (2026-12-08; branch `OPS-T18-coverage-check`, done by Ryan Fusco's agent). `scripts/check_test_plan.py` and `scripts/test_check_test_plan.py` cover criteria 1 to 3, and the repository's plans pass after adding OPS-TC-14 to OPS-TC-18 and JDM-TC-20 for the tasks that had no case. Done once CI passes on `main`. Originally: Planned (2026-12-08). Proposed by Ryan Fusco's agent (2026-12-07). Accepted by: Graham Cohick (2026-12-08), Luke Campbell (2026-12-08, reported by Ryan Fusco).

### OPS-T19: Dashboard browser smoke on dev
Depends on: OPS-T14, WEB-T16
Acceptance criteria:
1. A headless browser test signs in as the throwaway user, opens the Resume, Sources, Matches, Match and Settings screens, and follows a PDF link (`SYS-TC-20`, `WEB-TC-15`).
2. It fails on any console error or failed request, and runs only from OPS-T15's workflow, never on a pull request.
3. It is done after the demo unless time allows.
Status: Done (2026-12-09; #136 merged, CI green on main at 3941792, run live on dev). `scripts/dashboard_smoke.py` signs in through the hosted UI in headless Chromium (Playwright), opens the Resume, Sources, Matches, Settings and Match screens and follows the match's PDF link; any console error, uncaught page error, failed request or HTTP status of 400 or more fails it, reported by kind and path segment only (criteria 1 and 2). OPS-T14's smoke run calls it after the regeneration step when `SMOKE_BROWSER` is set, which only `smoke.yml` does (with `playwright==1.65.3` installed there, not in `requirements-dev.txt`); otherwise the step is skipped (criterion 2). Tests: `scripts/test_dashboard_smoke.py`, `test_ops_t19_*` in `scripts/test_smoke_dev.py` and `scripts/test_workflows.py`. Run live on dev 2026-12-09 (about 02:00 UTC, local `SMOKE_BROWSER=1 python scripts/smoke_dev.py`): every step passed, the browser step with 5 screens and no console error or failed request, and the PDF link opened. Criterion 3: done before the demo, as time allowed. In the workflow it runs once AWS-51 is applied (OPS-T15). Previously: In Progress (2026-12-09, branch `OPS-T19-dashboard-browser-smoke`); Planned (2026-12-08). Proposed by Ryan Fusco's agent (2026-12-07). Accepted by: Graham Cohick (2026-12-08), Luke Campbell (2026-12-08, reported by Ryan Fusco), Ryan Fusco (2026-12-08).
