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
Status: In Progress (checked 2026-12-06). Merged to `main` in PR #10, and `ci.yml` runs every folder's tests on `main` (OPS-T06), so that condition for Done is met. Criteria 1 to 3 are met (the four top-level folders; Terraform `>= 1.10` and Python 3.12 pinned; the root README's test commands). Criterion 4 isn't complete: every folder that exists in the Code Map has an `AGENTS.md` except `.github/workflows/`, and `infra/envs/` has one only in `infra/envs/dev/`. `services/dispatcher/` and the logging helper in `libs/` don't exist yet (no dispatcher for the Jobicy feed; OPS-T08), and each gets its `AGENTS.md` when it's created. Luke accepted criterion 4 on 2026-12-06. Finish the missing folder guidance above before marking the task Done.

### OPS-T02: Bootstrap the AWS account
Depends on: OPS-T01, OPS-001, OPS-004, OPS-005, OPS-006
Acceptance criteria:
1. A bootstrap configuration, run once by hand, creates the Terraform state bucket (versioned and encrypted, with native lockfile locking), the GitHub OIDC provider (*the account already has one for `token.actions.githubusercontent.com` from an earlier course; an account can hold only one per URL, so bootstrap reads it with a data source or imports it rather than creating it*), a deploy role, a read-only plan role, and seven ECR repositories (`api`, `scraper`, `renderer`, `parser`, `matcher`, `notifier`, `dispatcher`).
2. Each ECR repository has a lifecycle policy that keeps the last 10 images.
3. Everything is in `us-east-1`.
4. Running bootstrap a second time changes nothing.
5. Two people applying at the same time can't corrupt the state. A test confirms the second apply waits or fails on the lock.
Status: In Progress (2026-12-03, branch `OPS-T02-bootstrap`). Written in `infra/bootstrap/` and checked with 6 runs in `tests/bootstrap.tftest.hcl` (mocked provider, no AWS): the state bucket `froop-tfstate-<account>` (versioned, AES256, private, TLS only, `prevent_destroy`), the existing OIDC provider read with a data source, `froop-github-deploy` (trusts `main` and the `froop-dev` environment), `froop-github-plan` (trusts pull requests; `ReadOnlyAccess` minus student data and the key), the `froop-boundary` policy (OPS-T11 criterion 6), and seven ECR repositories, each keeping its last 10 images (`ecr_keep_images` allows OPS-015's renderer override). `README.md` is the run-once runbook: local apply, then `-migrate-state` into the bucket (`backend.tf.example`). Criteria 4 and 5 need the real account: a second `plan` showing no changes, and `check_lock.sh`. **Applied 2026-12-03** by Ryan Fusco's agent, at Ryan's go-ahead, to account 271992001041: 27 resources, and the state moved into `froop-tfstate-271992001041` (`froop/bootstrap/terraform.tfstate`; `backend.tf` is committed). Criterion 4: a second plan reports no changes. Criterion 5: `check_lock.sh infra/bootstrap` started two plans at once; one finished (exit 0) and the other failed with "Error acquiring the state lock". It's Done when this PR merges and CI runs its tests.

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
Status: In Progress (2026-12-03, branch `OPS-T03-modules-and-envs`, stacked on `OPS-T07-iam-and-secret`). Criterion 1: the `data` module (OPS-T04) and an `ops` skeleton (the alarm topic and the budget inputs; OPS-T08 and OPS-T09 fill it) join `app`, `ingestion`, and `resumes`. Criterion 2: only `envs/dev`, per OPS-013 (Accepted); the modules stay environment-agnostic. `envs/dev` composes `data` and `ops` always, `app` once the API image and the committed signing public key exist, and `ingestion` once the scraper image exists, all in one state (`froop/dev/terraform.tfstate`). Criterion 3: every listed setting is a variable in `variables.tf` with the agreed default (`terraform.tfvars.example` shows them). Criterion 4: `outputs.tf` exposes the table, buckets, secret ARN, alarm topic, API and dashboard addresses, and discovery queue. Tests: `infra/envs/dev/tests/` (6 runs, mocked provider). `discovery.yml` and `infra/README.md` follow the new image variable (`scraper_image_uri`) and state key; nothing had been deployed under the old key. Update 2026-12-06 (branch `OPS-T03-compose-resumes`): `envs/dev` now composes `resumes` (parser, Renderer, Notifier, and the digest schedules) when the three images (`parser_image_uri`, `renderer_image_uri`, `notifier_image_uri`), `ses_sender_address`, the app module, and the render queue exist, and every setting the module takes is a dev variable (`digest_schedules_enabled`, `digest_link_ttl_seconds`, `render_compile_timeout_seconds`, `fit`, `render_max_concurrency`, `bedrock_pricing`, `bedrock_pricing_version`, and the parser's `request_overhead_tokens`, which is `optional(number, 1000)` so a tfvars written before it existed still plans; `bedrock_pricing` and `fit` are new, so no older tfvars sets them). Its inputs come from `data` (table, buckets, signing-key secret), `ops` (alarm topic), and `app` (the CloudFront key pair and domain); its function names are outputs. **Gap:** the render queue is JDM-T10's, and `infra/modules/ingestion/` doesn't output it yet. Until it does, a `render_queue` variable in `envs/dev` carries it (OPS-Q14, Proposed for Luke Campbell), and the module isn't composed without it. Every module now reads `log_retention_days` (the `resumes` module's three log groups were the last with 14 in code), and dev passes it to `app`, `ingestion`, and `resumes`. Tests: `infra/envs/dev/tests/composition.tftest.hcl` (4 new runs, including an old-shaped parser override), `infra/modules/resumes/tests/delivery.tftest.hcl` (2 new runs), and `scripts/test_infra_conventions.py` (retention and required inputs). Because every deploy must pass every image, `deploy.yml` (OPS-T06) always supplies all of them, or `scripts/check_plan.py` stops a plan that would delete the module. What remains: the render queue from `ingestion` (OPS-Q14), a first dev deploy (through `deploy.yml`, OPS-T06, once Luke Campbell has set the `froop-dev` environment's variables), and real values for `ses_sender_address`, `bedrock_pricing`, and the parser's model in dev's settings. It's Done when dev deploys from it.

### OPS-T04: Data resources
Depends on: OPS-T03, DB-T01, OPS-I02, EB-018, DEL-007
Acceptance criteria:
1. The DynamoDB table is created exactly as DB-T01 defines it, including GSI1 to GSI3, TTL, and on-demand capacity.
2. **Uploads bucket:** private, accepts presigned POST uploads from the dashboard's origin, and sends object-created events for `uploads/` to the parser.
3. **Resumes bucket:** private, with no expiry rule. An optional move to Standard-IA after 30 days is allowed. Served only through CloudFront OAC.
4. **Static-site bucket:** private, served only through CloudFront.
5. Public access is blocked on all three buckets.
6. The table has deletion protection on (OPS-015, once Accepted).
Status: In Progress (2026-12-03, branch `OPS-T04-data-resources`). All six criteria are built in `infra/modules/data/` (`table.tf` reads `table.json` with `jsondecode`; `buckets.tf`; `outputs.tf`), with 5 checks in `tests/data.tftest.hcl` (`terraform test`, mocked provider, no AWS). Bucket names carry the account ID, since S3 names are global. As the note below says, the static-site and resumes bucket policies stay in WEB-T04's module, and the uploads bucket's event notification is EB-T07's (`infra/modules/resumes/parser.tf`); this module sets only a TLS-only policy on the uploads bucket. Point-in-time recovery is a setting, off by default (OPS-009). Built before OPS-T03 because the dev environment needs these outputs; OPS-T03 then composes it. It's Done when it deploys to dev.
Note (2026-12-03, Accepted by all three owners; Accepted by: Ryan Fusco (2026-12-06), Graham Cohick (2026-12-06), checked against `infra/modules/data/buckets.tf` and `infra/modules/app/cloudfront.tf`, where only the uploads bucket has its policy in `data`; Luke Campbell accepts (2026-12-06) so each bucket has a single policy writer): WEB-T04 (PR #31, merged) gives the static-site and resumes buckets their bucket policies in `infra/modules/app/cloudfront.tf`, because each policy names the CloudFront distribution that may read the bucket. A bucket has only one policy, so the `data` module must not set a bucket policy on those two buckets. If OPS-T04 needs a statement there (for example, denying requests without TLS), add it to WEB-T04's policies with Graham Cohick rather than writing a second policy. The uploads bucket isn't affected. Criteria 3 to 5 still belong to OPS-T04: the private buckets, the OAC-only access that WEB-T04's policies complete, and Block Public Access.

### OPS-T05: Images and the deployment contract
Depends on: OPS-T01, OPS-T02, OPS-003, OPS-004, OPS-011, OPS-I01
Acceptance criteria:
1. A shared base image (Python plus `libs/`) is built first. Each function's image adds only its own code and dependencies.
2. The `scraper` image has no browser. The `renderer` image is the only one with TeX.
3. Each image declares its handler entry point and reads all configuration from environment variables. A missing variable makes the function fail at start-up with a clear message.
4. Images are tagged with the commit SHA.
Status: In Progress (2026-12-06; merged to `main` in PR #57, then fixed in PR #89 to build single-manifest images Lambda accepts. Checked 2026-12-07: Deploy run 47729581038 built and pushed `api`, `scraper`, `parser`, `renderer` and `notifier`, and dev runs `api` and `scraper`. Still open: the `matcher` and `dispatcher` Dockerfiles, JDM-T10). Original notes: Criterion 1: `libs/froop_runtime/Dockerfile` is the shared base (the Lambda Python 3.12 image, a pinned `boto3`, and `froop_keys`, `froop_budget`, and `experience_bank`, with tests and fixtures removed); `scripts/build_images.py` builds it first and passes it to each function's Dockerfile as `BASE_IMAGE`. The `api`, `scraper`, `parser`, `notifier`, and `renderer` Dockerfiles now start `FROM ${BASE_IMAGE}` and add only their own code and requirements (each Dockerfile is an area's own file, so each change is small: the `COPY libs/...` lines went, `ARG BASE_IMAGE` and `FROM ${BASE_IMAGE}` came, and so did an `ENV FROOP_REQUIRED_ENV` line; the renderer's TeX stage is untouched). Luke Campbell's `discovery.yml` also changes, by two `docker build` lines and one `paths` entry only: it builds the scraper image by hand, so it now builds the base image first (`froop-base:local`, the default `BASE_IMAGE`). Criterion 2: tested from the Dockerfiles (no browser anywhere; TeX only in `renderer`). Criterion 3: each Dockerfile's `CMD` is its handler entry point, and `ENV FROOP_REQUIRED_ENV` lists the variables it can't run without; the base image's `ENTRYPOINT` (`entrypoint.sh`) runs `python -m froop_runtime` first, which exits 1 naming the missing variables (empty counts as missing) before the Lambda runtime starts. A test checks that Terraform sets every listed variable in the function's module. Criterion 4: `build_images.py` tags `froop-<name>:<full 40-character SHA>` and refuses anything else; the repositories are `IMMUTABLE`, so `deploy.yml` (OPS-T06) must skip an image whose tag already exists. Tests: `libs/froop_runtime/test_runtime.py` and `scripts/test_build_images.py`. Not done: `matcher` and `dispatcher` have no Dockerfile yet (JDM-T10; each starts `FROM ${BASE_IMAGE}` the same way and sets `FROOP_REQUIRED_ENV`), and no image was built where this was written (Docker's engine wasn't running), so the first CI image build is the real check of the Dockerfiles (PR #57 alone has no job that builds them except `discovery.yml`'s scraper build; the `images` job in OPS-T06, PR #61, builds the changed ones on every pull request). It's Done when CI builds every image and dev deploys them.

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
Status: In Progress (2026-12-06; merged to `main` in PR #61, with follow-up fixes in PRs #78 (OIDC trust), #80 and #89. Checked 2026-12-07: Deploy run 47729581038 passed every job, so `deploy.yml` has deployed dev. Only criterion 4, the required check on `main`, is left, and it's Luke Campbell's repository setting). Original notes: `ci.yml` has run every folder's unit tests on pull requests and pushes to `main` since 2026-12-02 (criterion 5). **Built in the PR:** Criterion 1: `ci.yml` now also has `lint` (`ruff check`, for the errors that break code only, rules in `pyproject.toml`; and `terraform fmt -check`), `web` (lint, type check, tests, and build when the dashboard, API or CI workflow changes), `terraform` (`validate` and `terraform test` for bootstrap, every module, and `envs/dev`), `terraform-plan` (pull requests from this repository only: dev's plan with the read-only role through OIDC, taking no lock and applying nothing; skipped with a notice until `AWS_PLAN_ROLE_ARN` and the other variables are set), `images` (builds the changed images and checks each stops at start-up with the missing-variable message), and `renderer-tex-tests` (builds the renderer image, checks its start-up message, and runs `services/renderer`'s tests inside it, where `pdflatex` exists; it fails if a test is skipped for want of TeX; this is the CI job DEL-T01 to DEL-T03 wait on). The TeX install in `services/renderer/Dockerfile` once hung on a CTAN mirror, so it now tries pinned mirrors in order, with timeouts and a bounded retry (`install-texlive.sh`; Ryan Fusco owns the Renderer and authorised the change). Criterion 2: `deploy.yml` (push to `main` only; dev only, OPS-013) calls `ci.yml` (so a deploy also builds the changed images once for the check, then `images` builds and pushes them), then `images` (builds and pushes only the changed images, plus any repository with no image, skipping a tag already pushed because the repositories are immutable), `terraform` (every image by digest from `scripts/ci_images.py`: the one tagged with the commit SHA, else, for an unchanged function, the image built at the nearest earlier commit on `main`, found by exact tag lookups and never by listing the repository, so a delayed rerun of an older commit pins that commit's images, looking back 200 commits on the first-parent line, and `digests` exits 1 naming any function whose repository has images but none in that range, rather than leave it out of the plan; then plan, `scripts/check_plan.py`, apply), and `dashboard` (builds with dev's outputs, `aws s3 sync`, CloudFront invalidation; skipped until the app module exists). Criterion 3: both use OIDC only, `deploy.yml`'s jobs through the `froop-dev` environment and the plan job with no environment (the plan role trusts pull requests), and a test checks that no workflow uses a secret or an access key. Criterion 5: the `unit-tests` job uses no AWS or Docker. Tests: `scripts/test_workflows.py`, `scripts/test_ci_images.py`. **Overlap with WEB-T16 (Graham Cohick's task, now `In Progress`):** `deploy.yml`'s `dashboard` job covers WEB-T16 criterion 2 (build with dev's Terraform outputs, upload, invalidate) and criterion 5 (OIDC only), and `ci.yml`'s `web` job covers the type check, test, and build parts of criterion 1. It does not cover: criterion 1's lint (the dashboard has no lint script) or its "can't be merged" part (a required check, criterion 4 here); criterion 3 (checking the served version); criterion 4 (no prod workflow exists, OPS-013; WEB-Q09). Criterion 6 (the OpenAPI types check) is covered by `.github/workflows/api-types.yml`, merged in PR #66; this PR doesn't duplicate it, and `ci.yml`'s `web` job doesn't generate types. **Not done, and for whom:** criterion 4, making `ci.yml` a required check on `main` (Luke Campbell's repository setting, with OPS-T13); the repository variables in `infra/bootstrap/README.md`, including the new `AWS_PLAN_ROLE_ARN` and an optional `TF_VARS_JSON` (they must be repository variables, since the plan job runs in no environment) and the `froop-dev` environment (Luke Campbell, as repository owner); a first real run, because none of the workflows has run on GitHub with AWS, so the first pull request and the first push to `main` are the real tests; and, until OPS-Q14 is answered, `TF_VARS_JSON` has to carry `render_queue`, or the `resumes` module isn't planned. `discovery.yml` (Luke Campbell's, JDM-T12) also applies dev by hand with the same state and its lock, and builds its own scraper image tagged differently; it should move to this workflow's images once the group agrees. `ruff` is a new dev dependency, pinned (`ruff==0.17.6` in `requirements-dev.txt`, which `ci.yml` reads), and needs the owners' confirmation. It's Done when the required check is set and dev has deployed from `deploy.yml`.

## Security, observability, and cost

### OPS-T07: IAM roles and the signing-key secret
Depends on: OPS-T03, OPS-I03
Acceptance criteria:
1. A reusable role pattern gives each Lambda its own role, with permissions listed per resource ARN.
2. The CloudFront signing key is stored in Secrets Manager. Only the `api` and `notifier` roles can read it.
3. A check in CI fails if any role uses `"Resource": "*"` for data access.
4. No secret appears in the repository, in CI settings, or in Terraform output.
Status: In Progress (2026-12-03, branch `OPS-T07-iam-and-secret`, stacked on `OPS-T04-data-resources`). Criterion 1: `infra/modules/lambda_role/` (one role and log group per function, the permissions boundary, and the caller's statements; 2 checks in its `tests/`). The existing modules define the same pattern inline, so nothing is moved; new functions such as the Matcher can use the module. Criterion 2: `infra/modules/data/signing_key.tf` creates the secret empty, with a resource policy that denies `GetSecretValue` to every principal except the `{prefix}-api` and `{prefix}-notifier` roles. Criteria 3 and 4: `scripts/check_iam.py` (tests in `scripts/test_check_iam.py`, run by `ci.yml`) fails on any Allow statement that grants table, bucket, queue, secret, or KMS data access on `"Resource": "*"`, and on any `aws_secretsmanager_secret_version`, which would put a secret's value in Terraform state. A permissions boundary may opt out with an `iam-check: allow-wildcard` comment. It's Done when it deploys to dev.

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
Status: In Progress (2026-12-06, branch `OPS-T08-T09-observability-budget`). Criterion 1: `libs/froop_log` (`Logger`: one JSON line per event with `service`, `environment` from `FROOP_ENV`, `requestId`, and the trace IDs; it drops fields named like tokens, secrets, email, resume text, LaTeX, descriptions, prompts, or bodies, any value that looks like an email address, a JWT, or a bearer token, and any free text over 200 characters or nested value). Criterion 2: `Logger.metric` writes EMF, with no dimensions, in the `Froop` namespace (`FROOP_METRICS_NAMESPACE`), for exactly the names in `froop_log.METRICS`: `PostingsFound`, `Matches`, `PdfsRendered`, `EmailsSent`, `BedrockSpendUSD` (the dollars of one call; summed per hour), `DeferredWork`, `InvalidRankingOutput`. Criterion 3: `infra/modules/ops/observability.tf`, one dashboard per environment with those metrics next to queue depth and Lambda errors, found by a search on the name prefix so no module has to list its queues and functions. Criterion 4: the DLQ, scrape-error, API 5xx, and SES bounce alarms already live in the modules that own those resources (OPS-I01) and notify this topic; the ops module adds the Bedrock spend alarms at `bedrock_alarm_percent` (default 80) of the platform's hourly and daily caps (the daily one sums the last 24 hours, so it can fire early, never late). Tests: `libs/froop_log/test_froop_log.py`, `infra/modules/ops/tests/ops.tftest.hcl`, `scripts/test_observability.py`. What remains: each area's handlers adopt `froop_log` (the scraper, parser, Renderer, and Matcher write EMF today in their own namespaces, `Froop/Discovery`, `Froop/Parser`, `Froop/Delivery`, and `Froop/Matcher`, which the dashboard and the spend alarms don't read), the Bedrock callers emit `BedrockSpendUSD`, and a dev deploy.

### OPS-T09: The monthly budget alert
Depends on: OPS-T03, OPS-009
Acceptance criteria:
1. An AWS Budgets cost budget of `monthly_budget_usd` (default: $50) alerts at the `budget_alert_percents` (default: 50, 80, and 100 percent of actual spend) and at 100 percent of forecast spend.
2. Alerts go to the team's SNS topic.
3. Changing the amount means editing `tfvars` and applying, with no code change.
Status: In Progress (2026-12-06, branch `OPS-T08-T09-observability-budget`). Criteria 1 and 2: `infra/modules/ops/budget.tf`, a `{prefix}-monthly` cost budget of `monthly_budget_usd` with an alert at each of `budget_alert_percents` of actual spend and at 100% of forecast spend, all on the alarm topic. The topic now has a policy that lets `budgets.amazonaws.com` (and CloudWatch) publish from this account only. Criterion 3: both are dev variables (`terraform.tfvars.example`). Tests: `infra/modules/ops/tests/ops.tftest.hcl` (`t09_*` runs) and `infra/envs/dev/tests/composition.tftest.hcl`. It's Done when it deploys to dev.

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
Status: In Progress (2026-12-07). The manual steps are tracked in `aws-deploy-tracker.md`, and the README's Project status view summarizes them.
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
Status: In Progress (2026-12-02; account setup only, which is not application code, so it starts before Phase 2). Progress 2026-12-03: criteria 5 and 6 are written as code in `infra/bootstrap/` (OPS-T02), and its `README.md` lists the remaining manual steps (criteria 2, 7, 8, and the `froop-dev` GitHub environment). Checked 2026-12-03 (read-only): the GitHub OIDC provider exists; Lambda concurrent executions is 1,000 (the increase request was granted). Criterion 8, model choice: Ryan chose the cheapest suitable Bedrock model rather than Anthropic's. Amazon Nova Micro (`us.amazon.nova-micro-v1:0`, inference profile) is AVAILABLE and AUTHORIZED for the account with no subscription or form, and supports Converse with a forced tool (EB-024). Its us-east-1 price (AWS Price List, 2026-12-03): $0.035 per million input tokens and $0.14 per million output tokens. Gemma 3 4B is slightly cheaper on output, but its tool-choice support on Converse isn't confirmed. Update 2026-12-07: the `froop-dev` GitHub environment exists (main-only branch policy), and the Matcher's model is Nova Micro (`us.amazon.nova-micro-v1:0`, Ryan Fusco's decision; see the deploy tracker, AWS-06). Still to do: the credits check (criterion 2).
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
Status: In Progress (2026-12-07; OPS-016 Accepted 2026-12-02). Criteria 1 and 2 exist on `main`, and the `.githooks` latest-main check is in use. Criteria 3 and 5 (branch protection and the required check) are GitHub settings for Luke Campbell, as the repository owner.
