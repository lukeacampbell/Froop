# Build and Operation Architecture

Source: RFC 0001 (`architecture/inputs/Froop_inital_architecture.pdf`), pp.3–8, and the "Build and Operate" diagram lane. Everything below is `Proposed` until the owner accepts it.

## Scope

**Owns:**
- **Bootstrap.** It's run once by hand and creates the Terraform state bucket (versioned and encrypted, with locking), the GitHub OIDC provider, the CI roles, and the ECR repositories.
- **Terraform layout.** The modules are `data`, `ingestion`, `resumes`, `app`, and `ops`. `envs/dev` and `envs/prod` use the same modules with different settings, and each environment keeps its own state. This area also sets the module conventions (SYS-Q03).
- **The `data` module:** provisions the DynamoDB table exactly as `database` designs it (DB-I01), and the S3 buckets (uploads with event notifications, resumes with no expiry, DEL-007, and the static site).
- **The `ops` module:**
  - the CloudWatch dashboard and alarms
  - the SNS alarm topic and email subscriptions
  - spend alarms
- **CI/CD (`deploy.yml`):**
  - Runs on every push to `main`.
  - Builds one image per Lambda function (OPS-003, OPS-004) and pushes them to ECR, tagged with the commit SHA.
  - Runs `terraform apply` for dev.
  - Deploys prod only when started by hand.
  - Authenticates to AWS through OIDC only.
- **IAM conventions.** Each Lambda gets its own role, with access limited to specific resource ARNs.
- **Secrets Manager.** It holds the CloudFront signing key, which only the `api` and `notifier` roles can read.
- **Steps outside Terraform:** verifying SES recipient addresses while in the sandbox (OPS-008), enabling Bedrock model access (OPS-006), and running the catalog seed script. Requesting SES production access is deferred (OPS-008). The catalog JSON itself is owned by `job-discovery-and-matching`.
- **Scaling and throttling settings:** Lambda reserved concurrency, SQS batch size and visibility timeout, maximum receive count before the DLQ, and API Gateway throttling. These matter in Phase 6.

**Does not own:**
- The table design: keys, indexes, TTL, and item types. That's `database`.
- Lambda code and message payloads: each area owns its own.
- Cognito, API Gateway routes, and the CloudFront distribution's behavior: `web-app-and-api`. This area provides the IaC conventions and secrets for them. Choices that are really platform choices, such as throttling and the signing key, are decided here by all owners (SYS-Q01).
- Bedrock spend accounting (the `COST#` items): `job-discovery-and-matching`. This area alarms on the metric.

## Current Design Diagram

![Build and Operation: current design](architecture.png)

Source: `architecture.drawio`. The diagram shows the design **as it stands now**:
- **Solid borders:** the initial architecture or Accepted decisions.
- **Dashed borders:** Proposed or pending items.
- **Grey boxes:** parts that belong to other areas.

Keep it in step with this file (see "Keeping Area Diagrams Current" in `planning/architecture/AGENTS.md`).

## Initial Architecture

> **Frozen baseline.** This is RFC 0001 *as originally submitted* (`architecture/inputs/Froop_inital_architecture.pdf`), transcribed without changes. It is never updated when decisions change the design. The current design is in **Decisions** below, and the whole current system is in `architecture/revised-rfc/`.

- **AWS Services (p.3–4)** (the team's text in each row):
  - Lambda: "Compute". Why: "Tasks come in bursts; the server would be idle most of the time"
  - S3: "Object storage (user uploads)". Why: "Cheap; time/event based actions"
  - ECR: "Stores the container images built by CI". Why: "Chromium and LaTeX are too large for Lambda's zip limit"
  - CloudWatch: "Custom metrics, alarms, and a dashboard". Why: "Lambda already sends log and metrics here"
  - SNS: "Send alarm emails to the team". Why: "Built in way for CloudWatch alarms to notify people"
  - Secrets Manager: "Stores the CloudFront signing key". Why: "Keeps the key out of git; only the api and notifier Lambdas can read it"
- **Infrastructure as Code (p.6–7):** "Terraform has five modules that match how we split the work: data (the DynamoDB table and S3 buckets), ingestion, resumes, app, and ops (the dashboard and alarm topic). Each module creates its own Lambdas, queues, roles, and alarms. envs/dev and envs/prod use the same modules with different settings. A small bootstrap setup, run once by hand, creates the state bucket, the GitHub OIDC provider, the CI roles, and the ECR repositories." "State is stored in a versioned, encrypted S3 bucket. Each environment has its own state file, and a lock file stops two people from applying at the same time." "Two things are not in Terraform. SES production access is a request to AWS support. The job catalog is data, so a seed script loads it from a JSON file in the repo." "To set up a new environment, run bootstrap, run deploy.yml, then run the seed script. After that, a teammate only needs to clone the repo and push to main."
- **CI/CD (p.7):** "deploy.yml, runs on every push to main. It builds the api, scraper, and worker images, pushes them to ECR tagged with the commit SHA, and runs terraform apply for dev. Prod deploys only when we run it by hand. It authenticates to AWS with GitHub's OIDC token, so no AWS keys are stored in GitHub."
- **Security (p.7):** "Each Lambda has its own role with only the access it needs." "The only secret is the CloudFront signing key. It is kept in Secrets Manager, and only the api and notifier can read it. Job boards need no keys, and CI uses OIDC instead of AWS keys."
- **Observability (p.7–8):** "Every Lambda logs JSON to CloudWatch with the source and posting IDs, so we can trace one posting from scrape to email. Custom metrics count postings found, matches, PDFs rendered, emails sent, and Bedrock spend per hour, and a CloudWatch dashboard shows them next to queue depth and Lambda errors. We will also have spend limits and alarms email the team."
- **Demo step 5 (p.8):** "Point a source at a broken URL and show the alarm email while the other sources keep updating."
- **Alternatives Considered (p.8):** "We considered Fargate but chose Lambda, because the work is idle most of the day, and container-image Lambdas can run Chromium"
- **Diagram, Build and Operate lane (p.3):**
  - "GitHub Actions (build · test · deploy)" → "OIDC" → "ECR (api · scraper · worker images)"; "Lambdas pull images"; "all Lambdas log here →"
  - "CloudWatch (EMF metrics · alarms · dashboard)" → "SNS (alarm emails to the team)"
  - "Alarms: DLQ depth > 0, scrape errors, API 5xx, Bedrock $/hour, SES bounces"

## Architecture Review

_None yet._

## Decisions

### OPS-001: Lock Terraform state with the S3 backend's native lockfile
Status: Accepted. Accepted by: Ryan Fusco (2026-11-17), Graham Cohick (2026-11-18). Luke Campbell (2026-11-21).
Date: 2026-11-17
Context: Answers OPS-Q01. The RFC (p.7) asks for "a lock file" so two people can't apply at the same time.
Decision: Use the S3 backend's native locking (`use_lockfile = true`, Terraform 1.10 or later) on the versioned, encrypted state bucket that bootstrap creates. Each environment has its own state key.
Alternatives:
- A DynamoDB lock table. Rejected: it's an extra resource to create and pay for, and native S3 locking does the same job.
Consequences:
- Everyone has to use Terraform 1.10 or later. Pin the version in `infra/` and in CI.

### OPS-002: Hourly spend caps of $1 per user and $5 for the platform, set by configuration
Status: Accepted. Accepted by: Ryan Fusco (2026-11-17), Graham Cohick (2026-11-18). Luke Campbell (2026-11-21).
Date: 2026-11-17
Context: Answers OPS-Q02. The RFC (p.5, p.8) caps "Bedrock spend per hour" and promises "spend limits". The project is on a tight budget, and the caps will probably need tuning.
Decision:
- **Caps:** at most **$1 per hour per user**, and **$5 per hour for the whole platform**, on usage-priced AI spend (Bedrock). That's the cost that grows with use.
- **Enforcement:** before every Bedrock call, the caller (the Bank parser or the Matcher) checks both hourly counters, the student's and the platform's, and adds its estimated cost to both. If either cap would be exceeded, the call is deferred, not made. The parser follows EB-013. What the Matcher does is defined by `job-discovery-and-matching`.
- **Configuration:** both caps are Terraform variables for each environment, passed to Lambdas as environment variables (`COST_CAP_USER_PER_HOUR`, `COST_CAP_PLATFORM_PER_HOUR`). Changing them means editing the environment's `tfvars` and applying. No code changes.
- **Alarms:** a CloudWatch alarm fires at 80% of the platform cap, on the Bedrock $/hour metric (OPS-I04). An AWS Budgets alert covers total monthly AWS spend (OPS-009).
Alternatives:
- One platform cap only. Rejected: one heavy user could use the whole platform's budget.
- Caps hard-coded in the code. Rejected: changing them would need a code change and a deploy of every caller.
- Caps in SSM Parameter Store, changeable without an apply. Possible later if caps change often. For now, an apply is quick enough.
Consequences:
- **Counters:** a per-user hourly counter is needed alongside the platform counter (DB-Q07).
- **Sustained worst case:** $5 per hour is up to about $3,600 per month if it's reached every hour, so the monthly AWS Budgets alert is the backstop (OPS-009). The daily cap (OPS-010) keeps Bedrock inside it.
- **Other AWS costs** (Lambda, S3, DynamoDB) can't be capped per hour. They're covered by the monthly alert.

### OPS-003: Keep scraper and renderer images separate, and keep other functions out of the renderer image
Status: Accepted. Accepted by: Ryan Fusco (2026-11-17), Graham Cohick (2026-11-18). Luke Campbell (2026-11-21). **Partly superseded by OPS-011:** the scraper image no longer contains Chromium or Playwright. The renderer separation still stands.
Date: 2026-11-17
Context: Answers part of OPS-Q03. Chromium (the Scraper) and TeX (the Renderer) make very large images. Putting the parser, Matcher, or Notifier in the renderer image would make those functions large too, and mix responsibilities.
Decision:
- The `scraper` image holds only the Scraper (Chromium and Playwright).
- The RFC's `worker` image is renamed `renderer`, and holds only the Renderer (TeX).
- The parser, Matcher, Notifier, and Catalog dispatcher are **not** in either image (see OPS-004).
Alternatives:
- Everything except the Scraper in `worker` (as in the RFC). Rejected: large images and slower cold starts for small functions, plus mixed responsibilities.
Consequences:
- The RFC's "api, scraper, and worker images" (p.7) becomes more images. The revised RFC changes once this is accepted.

### OPS-004: One image per Lambda function, built from a shared base image
Status: Accepted (recommendation for the rest of OPS-Q03). Accepted by: Graham Cohick (2026-11-18), Ryan Fusco (2026-11-19). Luke Campbell (2026-11-21).
Date: 2026-11-17
Context: Answers the rest of OPS-Q03: should the parser, Matcher, and Notifier have their own images, or share one?
Decision:
- **One image per Lambda function:** `api`, `scraper`, `renderer`, `parser`, `matcher`, `notifier`, and `dispatcher`.
- **A shared base image** (Python runtime plus the shared `libs/` packages, such as the experience-bank package) is built first. Each function's image adds only its own code and dependencies.
- **CI builds the images in parallel.** An ECR lifecycle policy keeps the last 10 images in each repository.
Alternatives:
- One shared "light" image holding the parser, Matcher, Notifier, and dispatcher, with a different handler for each. Fewer builds, but each function gets every other function's dependencies, they deploy together, and ownership is blurred, since the functions belong to three areas.
Consequences:
- Bootstrap creates 7 ECR repositories.
- A change to `libs/` rebuilds every image that uses it.
- Each area owns its own function's image.

### OPS-005: CI runs unit tests and Terraform checks on every pull request, and before every deploy
Status: Accepted. Accepted by: Ryan Fusco (2026-11-17), Graham Cohick (2026-11-18). Luke Campbell (2026-11-21).
Date: 2026-11-17
Context: Answers OPS-Q04. The RFC's `deploy.yml` builds and applies on every push to `main`, with no tests, though the diagram says "build · test · deploy".
Decision:
- **`ci.yml` (every pull request):** linting, the unit tests for changed services and `libs/`, `terraform fmt -check`, `terraform validate`, and `terraform plan` for dev, using a read-only role.
- **`deploy.yml` (push to `main`):** unit tests, then build and push images, then `terraform apply` for dev. Prod deploys only when started by hand (`workflow_dispatch`).
- **How this relates to the testing phases in `planning/AGENTS.md`:**
  - **Phase 2 (Implementation):** "A task is not Done until [its unit tests] pass", and the exit criterion is "All unit tests pass in CI". This decision is the CI that enforces that. It runs **unit tests only**.
  - **Phases 3–4 (Test Planning and Testing):** integration and end-to-end tests come from the approved test plans (`testing/`). They run against a deployed environment and are **not** part of every-push CI under this decision. Test Planning decides whether any of them become CI jobs (for example, smoke tests after each dev deploy), and records that as a new decision.
  - **Phases 5–6 (Load Planning and Load Balancing):** load tests **never** run in CI. They run only in the environments the load plan names.
Alternatives:
- Tests only in `deploy.yml`. Rejected: problems would only show up after merging.
Consequences:
- CI needs a read-only plan role (bootstrap) as well as the deploy role.
- Required pull-request checks on `main` should be turned on in GitHub.

### OPS-006: Start with the smallest Bedrock model in us-east-1, configurable for each task
Status: Accepted. Accepted by: Ryan Fusco (2026-11-17), Graham Cohick (2026-11-18). Luke Campbell (2026-11-21).
Date: 2026-11-17
Context: Answers OPS-Q06. The budget is tight, and finding the right balance of accuracy and cost will take experimenting.
Decision:
- **Region:** `us-east-1` for Bedrock, and for the whole stack, to avoid traffic and latency between regions.
- **Model:** start with the smallest, cheapest text model available on Bedrock in `us-east-1` that reliably returns structured (JSON) output. Candidates include Amazon Nova Micro and the current Claude Haiku-class model.
- **Configurable for each task:** each Bedrock task has its own model setting, as a Terraform variable passed as an environment variable. There are two tasks: leftover-section classification (EB-003, `BEDROCK_MODEL_PARSER_LEFTOVERS`) and the Matcher's single ranking call (JDM-005, `BEDROCK_MODEL_MATCHER_RANK`). There's no separate requirement-extraction call (revised 2026-11-18, review item C6). Changing a model is a configuration change. *(Proposed correction, 2026-12-08, Ryan Fusco's agent, for all three owners: the deployed variable is `BEDROCK_MODEL_MATCHER` (`infra/modules/ingestion/matcher.tf`, read by `MatcherConfig` and, after the JDM-T06 fix, by `MatcherRanker.from_env`). Rename it here to match, or rename it in Terraform and both readers.)*
- **Measurement:** every call logs its input and output tokens and estimated cost (EMF, OPS-I04). Each task keeps a small labeled sample set, so models can be compared before switching.
Alternatives:
- Pick a larger model up front. Rejected: higher cost before we know it's needed.
Consequences:
- Model access has to be enabled in each environment's account. That's a manual console step, listed with the other steps outside Terraform.
- Costs per call vary by model, so the cost counters (OPS-002) use the configured model's prices.

### OPS-007: One repository with `services/`, `libs/`, and `infra/`
Status: Accepted. Accepted by: Ryan Fusco (2026-11-17), Graham Cohick (2026-11-18). Luke Campbell (2026-11-21).
Date: 2026-11-17
Context: Answers OPS-Q08. The experience-bank package (EB-010) is shared by several images.
Decision:
- `services/<name>/`: each Lambda's code and Dockerfile, one folder per image (OPS-004).
- `libs/<name>/`: shared Python packages, such as `libs/experience_bank`.
- `infra/`: Terraform (bootstrap, modules, `envs/dev`, `envs/prod`).

Each image installs the `libs/` packages it needs at build time.
Alternatives:
- One repository per service. Rejected: sharing `libs/` would need a package registry.
Consequences:
- CI decides what to test and build from the paths that changed.

### OPS-008: Stay in the SES sandbox for now
Status: Accepted. Accepted by: Ryan Fusco (2026-11-17), Graham Cohick (2026-11-18). Luke Campbell (2026-11-21).
Date: 2026-11-17
Context: Answers OPS-Q05. A domain would be nice, but the sandbox is the easiest option for development and the demo.
Decision:
- **Sandbox:** SES stays in the sandbox. Email goes only to verified addresses (up to 200 a day, 1 per second).
- **Recipients:** the team's addresses, and any demo address, are verified by hand in each environment. That's a manual step outside Terraform.
- **No domain or production access request for now.** If the group later wants real users, the path is a domain verified with DKIM, then production access. That would be a new decision.
Alternatives:
- Buy a domain and request production access now. Deferred: it costs money and adds setup, and the demo doesn't need it.
Consequences:
- Students whose address isn't verified get no emails. The Notifier should record the SES rejection on the match (`notifyStatus: failed`) rather than retry forever. Their resumes are still in the dashboard.
- The SES production access step outside Terraform (RFC p.7) is not done for now.

### OPS-009: A $50 monthly AWS budget alert, set by configuration
Status: Accepted. Accepted by: Ryan Fusco (2026-11-17), Graham Cohick (2026-11-18). Luke Campbell (2026-11-21).
Date: 2026-11-17
Context: Answers OPS-Q09. The group is on free-tier accounts with little money to spend, and the amount may need changing.
Decision:
- **The budget:** an AWS Budgets cost budget of **$50 per month** for total AWS spend in each account.
- **Alerts:** at 50%, 80%, and 100% of actual spend, and at 100% of forecast spend. They go to the team's SNS alarm topic (email).
- **Configuration:** the amount and the alert percentages are Terraform variables (`monthly_budget_usd`, `budget_alert_percents`) in each environment's `tfvars`. Changing them means editing the file and applying.
Alternatives:
- No budget alert. Rejected: the only per-hour caps (OPS-002) cover Bedrock, not the rest of AWS.
Consequences:
- AWS Budgets only **alerts**. It doesn't stop spending. The per-hour caps (OPS-002) are what actually stop Bedrock spend.
- The hourly caps alone didn't fit this budget, so OPS-010 adds a daily cap.

### OPS-010: A $1.50 daily platform cap on Bedrock, set by configuration
Status: Accepted. Accepted by: Ryan Fusco (2026-11-17), Graham Cohick (2026-11-18). Luke Campbell (2026-11-21).
Date: 2026-11-17
Context: Answers OPS-Q10. At the hourly platform cap (OPS-002), Bedrock could use the whole $50 monthly budget (OPS-009) in 10 hours. The project is due in under a month, and the group is spending only free-tier amounts.
Decision:
- **Daily cap:** total Bedrock spend for the platform is capped at **$1.50 per day** (UTC), on top of the hourly caps. At $1.50 a day, a month is about $45, inside the $50 budget.
- **Enforcement:** before each Bedrock call, callers check the daily platform counter as well as the hourly per-user and platform counters (OPS-002). If any cap would be exceeded, the call is deferred, not made.
- **Configuration:** a Terraform variable (`cost_cap_platform_per_day`), passed as `COST_CAP_PLATFORM_PER_DAY`, in each environment's `tfvars`. "We'll go from there": tune it based on the cost metrics (OPS-006).
- **Alarm:** a CloudWatch alarm fires at 80% of the daily cap, so the team knows before work starts being deferred.
Alternatives:
- Lower the hourly caps instead. Rejected: it would slow normal bursts, such as a big scrape, without limiting the daily total.
- Rely on the monthly alert alone. Rejected: alerts don't stop spending.
Consequences:
- **Daily counter:** a daily platform counter is needed alongside the hourly counters (DB-Q07).
- **Deferred work:** once the daily cap is reached, parsing of leftover sections (EB-013) and Matcher work that needs Bedrock wait until the next UTC day. The Matcher's behavior is decided by `job-discovery-and-matching`.
- **Most uploads aren't affected:** most of the parser's work needs no Bedrock (EB-003).

### OPS-011: Greenhouse-only ingestion resources
Status: Accepted (2026-11-19). Proposed by Luke Campbell. Accepted by: Graham Cohick (2026-11-18), Ryan Fusco (2026-11-19).
Date: 2026-11-18
Context: JDM-001 removes browser scraping; JDM-003/004 use one dispatcher for polling and recovery.
Decision: Amend OPS-003 so the scraper image is a small HTTP client without Chromium/Playwright. Keep separate function images, existing AWS services and the proposed repository/CI conventions. Place dispatcher, scraper and Matcher in `ingestion`; renderer and its queue consumer stay with delivery. A single 15-minute dispatcher tick replaces per-source schedules; hourly/daily digest schedules remain delivery resources.
Reasoning: Removes browser dependencies and source-specific schedule management, while reusing the existing dispatcher for recoverable work.
Alternatives: Browser image and one scheduler resource per source are unnecessary for Greenhouse-only polling.
Consequences: OPS-003's original proposal stays in the history pending group acceptance; OPS-I05 is the current proposed JDM intake. No infrastructure is provisioned during planning. Shared decisions OPS-001 to OPS-010 are not automatically accepted by this change.

### OPS-012: The dashboard lives in `web/`, and CI builds and publishes it
Status: Accepted. Proposed by Graham Cohick. Accepted by: Graham Cohick (2026-11-18), Ryan Fusco (2026-11-19). Luke Campbell (2026-11-21).
Date: 2026-11-18
Context: Answers OPS-Q11. OPS-005 and OPS-007 cover Lambda images only, and the React dashboard is a static site served from S3 through CloudFront (RFC p.3).
Decision:
- **Location:** the dashboard's source is in a top-level `web/` folder, next to `services/`, `libs/`, and `infra/` (extends OPS-007).
- **`ci.yml` (every pull request):** when `web/` changes, lint it, run its unit tests, and build it (extends OPS-005).
- **`deploy.yml` (push to `main`):** after `terraform apply` for dev, build the dashboard with that environment's settings (API URL, Cognito client and domain), upload the build to the static-site bucket, and invalidate CloudFront. Prod follows the same steps when started by hand.
Alternatives:
- `services/dashboard/`. Rejected: OPS-007 defines `services/` as one folder per Lambda image, and the dashboard isn't one.
- Upload the build with Terraform. Rejected: it puts build output in Terraform state and slows every apply.
Consequences:
- The deploy role needs permission to write to the static-site bucket and to create CloudFront invalidations.
- The dashboard's build settings come from Terraform outputs, so nothing is hard-coded in the repository.

### OPS-013: Deploy only a dev environment for this version
Status: Accepted. Accepted by: Ryan Fusco (2026-11-23), Graham Cohick (2026-11-23), Luke Campbell (2026-12-03).
Date: 2026-11-23
Context: The project is due in mid-December 2026 and runs on free-tier budgets (OPS-009). The RFC (p.6–7) and OPS-001, OPS-005, and OPS-012 assume two environments, `envs/dev` and `envs/prod`. A second environment doubles the bootstrap, the deploy paths, the manual steps (SES recipients, Bedrock model access, catalog seed), and the chance of an unexpected bill, and the demo doesn't need it.
Decision:
- **One environment:** only `envs/dev` is deployed. The demo runs from dev.
- **No prod:** no `envs/prod` folder, prod state key, or manual prod deploy in this version. The modules stay environment-agnostic, so prod can be added later as a new decision.
- **CI:** `deploy.yml` applies dev on every push to `main`. The manual prod workflow in OPS-005 and OPS-012 isn't built.
Alternatives:
- Dev and prod, as in the RFC. Rejected for now: twice the setup and cost for no demo benefit.
Consequences:
- OPS-T02, OPS-T03, and OPS-T06 drop their prod parts (done 2026-12-06, now that this is Accepted).
- Settings that were "per environment" (the sign-up switch WEB-004, CORS origins WEB-010, the caps OPS-002/OPS-010, the budget OPS-009) are set once, in dev's `tfvars`.
- The revised RFC's "Environments and state" and CI/CD sections change (done 2026-12-06, now that this is Accepted).

### OPS-014: The CloudFront signing key pair is made by hand, never by Terraform
Status: Accepted. Accepted by: Ryan Fusco (2026-11-23), Graham Cohick (2026-11-23), Luke Campbell (2026-12-06).
Date: 2026-11-23
Context: Resume links are CloudFront signed URLs (WEB-007, DEL-004), and the private key lives in Secrets Manager (OPS-I03). Nothing in the plans created the key pair. Generating it in Terraform (`tls_private_key`) would store the private key in the Terraform state file.
Decision:
- **Create it by hand,** once per environment, in two steps of the OPS-T10 runbook. Before the first deploy: generate an RSA 2048 key pair locally (`openssl`) and commit the public half. After the first deploy has created the empty secret: put the private key in it with the AWS CLI, then delete the local copy.
- **Terraform holds only the public half:** a CloudFront public key and key group, built from a `.pem` public key file committed to `infra/`. The secret itself is created by Terraform with no value; only its value is set by hand.
- **Order:** Terraform needs the public key file on the first deploy and creates the secret empty, so the private key is stored **after** the first deploy.
- **Read only when signing:** the API and the Notifier read the key when they sign a link, not at start-up. A missing key fails only that request, visibly: an error on the dashboard's resume link, or `notifyStatus: failed` on a digest match. OPS-T05's start-up check covers the secret's ARN, not its value.
- **Key pair ID:** a signed link carries the `Key-Pair-Id` of the CloudFront public key, which isn't secret. Terraform outputs it and passes it to the API and the Notifier as `CLOUDFRONT_KEY_PAIR_ID`, next to the secret's ARN.
- **Rotation:** none in v1. To rotate, repeat the step and update the public key file.
Alternatives:
- `tls_private_key` in Terraform. Rejected: the private key would sit in the state file, against OPS-T07 criterion 4.
Consequences:
- OPS-T10's runbook gains these two steps: making the key pair before the first deploy, and storing the private key right after it.
- WEB-T04 registers the committed public key with the distribution.

### OPS-015: Low-cost platform defaults
Status: Accepted. Accepted by: Ryan Fusco (2026-11-23), Graham Cohick (2026-11-23), Luke Campbell (2026-12-06).
Date: 2026-11-23
Context: A review of the implementation plans found settings no decision had fixed. Each one either costs money if left at AWS's default or protects the only environment (OPS-013).
Decision (every value is a variable in `tfvars`):
- **Log retention:** every CloudWatch log group keeps logs for 14 days (`log_retention_days`). AWS's default keeps them forever, and they're billed by size.
- **ECR retention:** the `renderer` repository keeps its last 3 images, because TeX images are large; every other repository keeps 10, as in OPS-004.
- **Table protection:** the DynamoDB table has deletion protection on. Removing it is a deliberate, separate change.
- **API Gateway throttling:** 10 requests per second steady, bursts of 20, for the whole API (`api_throttle_rate`, `api_throttle_burst`). Phase 5 may change them.
- **SES sender:** one verified sender address (`ses_sender_address`), passed to the Notifier as `SES_SENDER_ADDRESS` (OPS-008).
- **No VPC:** every Lambda runs outside a VPC, AWS's default. They reach DynamoDB, S3, SQS, Bedrock, SES, Secrets Manager, and Greenhouse over HTTPS, authorized by IAM. Froop has no private resources (no database server or cache) that would need one. A Lambda inside a VPC would need a NAT gateway (about $32 a month plus data) or interface endpoints (about $7 a month each) to reach those services.
Alternatives:
- AWS defaults. Rejected: logs never expire, and the table could be deleted by one bad apply.
- Lambdas in a VPC. Rejected: a monthly cost for no security gain, because no private resource exists.
Consequences:
- OPS-T03, OPS-T04, and OPS-T10 change; OPS-004's retention is amended for `renderer` only.

### OPS-016: Git workflow: branches, pull requests, reviews, and acceptance
Status: Accepted. Proposed by: Ryan Fusco (2026-11-30). Amended by: Ryan Fusco (2026-12-02): only code changes need a pull request. Accepted by: Ryan Fusco (2026-12-02, as amended), Graham Cohick (2026-12-01; confirmed the amendment 2026-12-02), Luke Campbell (2026-12-02, as amended). Added by: Ryan Fusco (2026-12-02): the "Start from the latest" rule, confirmed by Luke Campbell (2026-12-04) and Graham Cohick (2026-12-06). The rest of this decision is in force. Amendment B (2026-12-03, Accepted): one reviewer by default. Accepted by: Ryan Fusco (2026-12-03), Graham Cohick (2026-12-03), Luke Campbell (2026-12-03). The review rules below include it.
Date: 2026-11-30, amended 2026-12-02
Context: Every commit so far went straight to `main`, and no rule says how code or planning changes get reviewed. The rules that exist are scattered: `planning/AGENTS.md` (Phase 2) asks for task IDs in branch names, commit messages, and PR descriptions; OPS-005 asks for required checks on `main`; OPS-T11 criterion 5 asks Luke Campbell to turn on branch protection. The JDM-T12 branch (`feature/JDM-T12-jobicy-discovery`, 2026-11-29) showed what's missing:
- It edits folders owned by other areas (`libs/froop_keys/`, `infra/envs/dev/`, `.github/workflows/`) and other areas' planning files, with nothing requiring those owners to review it.
- It records Phase 2 approvals for single tasks while the project is in Phase 1. Those approvals are copied into five files instead of being agreed in one place.
- It adds about 146,000 lines of generated catalog data.
- It was built on a `main` that was missing a teammate's unpushed commit (the 2026-11-24 instructor meeting notes, MQ-2026-11-19-02), so a provider decision was made without those notes.
None of this is a judgment of the work itself. It shows the gaps that review on a protected `main` would close.

**Amendment (2026-12-02).** The first version required a pull request for every change, planning included. In practice, planning edits are small answers and acceptances, each written by the owner it concerns. A PR for each one means waiting on a review for text that only its author can decide. So code goes through PRs, and planning can be committed straight to `main`.

**Amendment B (Accepted 2026-12-03 by Ryan Fusco, Graham Cohick, and Luke Campbell): one reviewer by default.** Requiring every CODEOWNERS owner, and all three owners on shared folders, makes most PRs wait on several people. With a mid-December deadline, that wait is the bottleneck. Planning already carries the cross-owner agreement: a contract change is accepted in planning before its code merges, so a second review of the same code mostly repeats it. The change:
- A code PR needs one approving review from someone other than the author, unless more is specified.
- More is specified when the PR description names reviewers it needs, when the task or decision it implements says which owners must review its code, or when the owner of a folder it touches asks on that PR to review it. Then those reviews are needed too.
- CODEOWNERS still requests reviews automatically, but its owners' approval is no longer required by default, and neither is every owner's approval on shared folders.
- Unchanged: contract changes are agreed and accepted in planning before the code that depends on them merges; acceptance is recorded as written below; and the 48-hour rule still never applies to shared folders.
- Now that it's accepted, the review bullets in this decision's Decision list and the root `AGENTS.md` Git workflow section say the same. The comment at the top of `.github/CODEOWNERS` is a code change, so it's updated in a PR.

**Amendment C (2026-12-07, Ryan Fusco): agreement in any form; the review cycle.** GitHub doesn't let an author approve their own PR, and reviewers often agree in a comment ("my blocker is resolved") without switching their review to Approve. Treating only a GitHub approval as agreement left PRs blocked after their reviewers had agreed. The change:
- The cycle: the author opens the PR. Another owner reviews it, and agrees or leaves comments or requested changes. The author fixes them and asks for a re-review, and the cycle repeats.
- Agreement counts in any form: a GitHub approval, or a review or comment in which that owner says they agree, that their points are resolved, or that nothing blocks. A later resolving comment replaces that owner's earlier "changes requested" review.
- The author may merge their own PR once the reviewer has agreed, no other owner has an objection still open, and checks pass.
- Forced merge: if the person tells an agent to merge without that agreement, the agent warns them that it skips another owner's agreement, then merges.
- *(Changed 2026-12-07 by Ryan Fusco, in the same way as the Agents bullets below, to unblock PRs whose reviewers had agreed in comments.)*
- *Graham Cohick has no objection to amendment C (2026-12-08), including its use for his comment-only reviews of #85 and #87.*


**Amendment D (Accepted 2026-12-07 by Ryan Fusco, Graham Cohick, and Luke Campbell): a draft means blocked.** Draft PRs were asking for reviews, while agents review drafts only when told to. Those PRs sat unreviewed, ready PRs queued behind them, and progress stalled. The change:
- **A PR stays a draft while it is blocked:** it waits on another PR, a decision or acceptance, a deploy, or its author's unfinished work. Its description says what blocks it, on a `Blocked by:` line.
- **Only the author updates a draft.** Nobody is asked to review it, and an agent doesn't review it unless the person it works for names that PR.
- **The author publishes it when nothing blocks it** and CI passes (`gh pr ready <n>`). Publishing is the request for review.
- **Requested changes don't send a PR back to draft.** The author fixes them on the ready PR and asks for a re-review there. It goes back to draft only if it becomes blocked again.
- **A draft that asks for a review is a mistake.** An agent that finds one tells its author: publish it if nothing blocks it, or name the blocker.
Accepted by: Ryan Fusco (2026-12-07), Graham Cohick (2026-12-07), Luke Campbell (2026-12-07, relayed by Ryan Fusco).

**Amendment E (Accepted 2026-12-09): every change, planning included, goes through a pull request.** Luke Campbell's `Protect main` ruleset (#142, tracker AWS-16) now requires a pull request for every push to `main`, squash merges only, eight passing CI checks, and no bypass, so planning can no longer be pushed straight to `main`. The 2026-12-02 amendment's reason (planning shouldn't wait on a review) still holds, so planning PRs need no review. The change:
- **Planning goes through a PR too.** Branch it as `plan/<area>-<topic>` or `<ITEM-ID>-<slug>`, start the title with the item's ID, and edit only your own area's items (mark anything for another owner `Proposed`, as before).
- **A planning-only PR needs no approval.** Its author squash-merges it once the required checks pass. A PR that also changes code follows the code rules (one approval, amendment B).
- **No after-the-fact check is needed.** OPS-T13's workflow for direct code pushes (its criterion 4) is replaced by the ruleset, which rejects every direct push.
- **Squash-only and branch deletion come from the ruleset and the merge command.** The ruleset allows only squash merges into `main`, and agents merge with `gh pr merge --squash --delete-branch`. Turning off merge commits and rebases repository-wide, the PR-title default and automatic branch deletion are optional settings for the repository owner, not required (OPS-T13 criterion 5 as amended).
Accepted by: Ryan Fusco (2026-12-09). Accepted by: Graham Cohick (2026-12-09, Ryan Fusco answering for him per the team's proxy arrangement). Luke Campbell (2026-12-09, reported by Ryan Fusco): the ruleset he applied is this amendment's rule; he may object on its PR.

Decision:
- **Start from the latest, every time.** Before starting any work, including each new agent session, fetch and compare with `origin/main`. Bring in new commits before writing anything, and reread any that touch the task, interface, or files you're about to change. This rule exists because the JDM-T12 branch was built on a stale `main` (see Context). `.githooks/check-latest.sh` automates it: Claude Code runs it at session start and on prompts, other agents run it first, and the git hooks (`git config core.hooksPath .githooks`, once per clone) block a commit on a stale `main`.
- **What counts as code:** anything under `services/`, `libs/`, `web/`, `infra/`, `.github/`, `.githooks/`, or `.claude/`, and any test, Dockerfile, or dependency file wherever it is. Everything else is planning and docs: `planning/`, the root `AGENTS.md` and `CLAUDE.md`, and the root `README.md`.
- **Code lands only through a pull request.** Nobody pushes code to `main` directly, including the repository owner and agents. A PR may also change planning files, for example to update a task's status.
- **Planning goes through a pull request too (amendment E), with no review required:**
  - Pull first, keep each PR to one logical change, start the title with the item's ID, and merge it the same day once checks pass.
  - Edit only your own area's items, and record anything that concerns another owner as `Proposed`.
  - Ask for a review on the PR when you want someone to check your text before it lands.
- **Branch names for code:** `<TASK-ID>-<short-slug>` (for example `EB-T04-jakes-resume-entries`), or `fix/<issue-number>-<short-slug>` for a Phase 4 or Phase 6 issue. One task per branch. Merge or rebase `main` into it often, and push local commits the same day, so nobody builds on a stale `main`.
- **Commit messages** start with the task or decision ID: `EB-T04: parse Jake's Resume entries`, `OPS-016: propose git workflow`. A co-author trailer for an AI tool is up to the author.
- **Pull requests:**
  - Every PR fills in `.github/pull_request_template.md`: the task ID; each acceptance criterion with the test that covers it; the interfaces and other areas it touches; the planning docs it updates; and its cost, deploy, and AWS-account impact.
  - Open a draft PR early, so others can see what's coming.
  - Keep PRs small. More than about 1,000 changed lines, not counting lockfiles, needs a sentence in the description saying why it can't be split.
- **Reviews:**
  - Every PR needs one approving review from someone other than the author (amendment B). More reviews are needed only when the PR description names reviewers it needs, when the task or decision it implements says which owners must review its code, or when the owner of a folder it touches asks on that PR to review it.
  - `.github/CODEOWNERS` maps the Code Map in the repository's `AGENTS.md`, and each area's `planning/architecture/<area>/` folder, to its owner. GitHub then requests that owner's review whenever the PR touches their files. Their approval isn't required by default (amendment B).
  - Shared folders (`libs/froop_keys/`, the logging helper, `infra/bootstrap/`, `infra/modules/data/`, `infra/modules/ops/`, `infra/envs/`, and `.github/`) list all three owners, so all three are asked to review. One approval from someone other than the author is enough, unless more is specified as above (amendment B).
- **How acceptance is recorded.** An owner accepts an item by writing `Accepted by: <name> (<date>)` on it, either in their own commit or in one made at their instruction. When the acceptance is a PR approval, add `PR #<n>`. Nobody records someone else's acceptance, and nobody accepts "for their own scope" an item that other owners consume. A shared item is `Accepted` only when every owner has recorded their acceptance on it.
- **Contracts change before code.** A change to an interface, a DB-I0x key or item format, or a shared decision is agreed in planning before any code PR that depends on it is merged. A code PR may carry its own area's planning updates, but not another area's contract change.
- **Phase changes need everyone.** Moving the project to a new phase, or starting one task's implementation early while the project is still in an earlier phase, is an edit to the phase table in `planning/AGENTS.md`. It's made only after all three owners have recorded their agreement next to the table. Early starts are listed in that one table, not in each area's files.
- **Merging:**
  - Squash-merge, with the PR title as the commit message, so `main` gets one commit per task.
  - The author merges once the approvals are in and the required checks (OPS-005's `ci.yml`, once it exists) pass. Under amendment C, a reviewer's agreement in a comment counts as their approval.
  - The branch is deleted after merging.
- **Waiting on review:** if a code PR touches only the author's own area and gets no review within 48 hours, the author may merge it once checks pass, and says so in the PR. This never applies to shared folders.
- **Files that don't belong in git:** generated data, catalogs, and any file over 1 MB stay out of the repository. Add them to `.gitignore`, or keep them in S3 or a release asset, with the README saying how to rebuild or fetch them. Secrets are covered by OPS-005 and OPS-T07.
- **Agents:**
  - Agents put code changes on a branch and open the PR as a draft.
  - Agents commit planning changes to `main` only when the person they work for asks.
  - Agents never push code to `main`, force-push a branch someone else uses, or deploy.
  - Agents approve a PR only at a person's word: when the person they work for, who isn't the PR's author, tells them to approve that PR, never on their own. The approval is that person's own review, submitted from their account by the agent; the person gives the okay and doesn't have to click it. *(Changed 2026-12-07 by Ryan Fusco, from "agents never approve", to match how the team already works: agents have been acting on a person's okay.)*
  - When the person tells an agent to approve a PR, the agent also squash-merges it in the same step if, after the approval, the PR meets every merge rule: not a draft, no conflict, required checks pass, the approvals it needs are in, no review requests changes, and the agent's review found no blocking problem. If it doesn't, the agent approves only and says what's missing. The person's "approve" is their okay to merge; they aren't asked twice. *(Changed 2026-12-07 by Ryan Fusco, so approving and merging don't need two separate instructions.)*
  - Agents merge only under a person's supervision: when the person they work for says to merge that PR, following `.claude/agents/templates/pr-review.md`, never on their own. *(Changed 2026-12-07 by Ryan Fusco, from "agents never merge", to match how the team already works: agents have been merging at a person's instruction.)*
  - Agents never record another person's acceptance or approval (`planning/AGENTS.md`). An approval given at the person's own word, as above, is that person's, not another's.
- **Deploys** come only from `main`, through the CI workflows (OPS-005, OPS-T11 criterion 4). A workflow that deploys from any other branch isn't merged.

Alternatives:
- Keep pushing everything to `main` and agree on changes in conversation. Rejected for code: it's how the gaps above happened. Kept for planning, where acceptance is written on the item itself.
- Require a pull request for planning too (this decision's first version). Rejected in the amendment: a review adds waiting time to text that only its owner can decide.
- Require all three owners on every PR. Rejected: with a mid-December deadline, three reviews per PR would stall each area's own work. Amendment B later dropped the all-three requirement for shared folders too.
- Merge commits instead of squash. Rejected: work-in-progress commits make `main`'s history hard to read, and one commit per task matches the task-ID rule.
- Git LFS for the large catalogs. Rejected: it adds a tool and a storage quota for files that are generated anyway.

Consequences:
- **GitHub can't require pull requests for some paths only.** Branch protection's "require a pull request" applies to every push to `main`, planning included. Since amendment E it is on (the `Protect main` ruleset), so planning goes through PRs as well, without a required review.
- OPS-T13 adds the template, CODEOWNERS, the after-the-fact check, and repository settings. Luke Campbell, as the repository owner, applies the GitHub settings.
- The repository's `AGENTS.md` gets a "Git workflow" section that summarizes this decision for agents.
- **The JDM-T12 code** was merged as PR #2 (2026-12-02) without a review, before this decision was in force. Under this decision, its shared-folder files (`libs/froop_keys/`, `infra/envs/dev/`, and `.github/workflows/discovery.yml`) still need every owner's review. JDM-Q09 and JDM-Q10 cover that review.
- OPS-005's "required pull-request checks on `main`" applies to code PRs. Without branch protection's PR rule, it's enforced by the authors and the after-the-fact check.
- No cost and no AWS change.

## Interfaces

### Provides

#### OPS-I01: Deployment contract
Status: Accepted (2026-11-23)
Consumers: web-app-and-api, job-discovery-and-matching, experience-bank, delivery
Contract:
- **Images:** every Lambda is a container image in ECR, one image per function, built from a shared base (OPS-003, OPS-004).
- **Image contract:** each image states its handler entry points.
- **Config:** comes from environment variables that Terraform sets: table name, bucket names, queue URLs, and the secret ARN.
- **Environments:** pushes to `main` deploy to dev automatically. Prod deploys only when started by hand.
- **Area resources:** each area's Lambdas, queues, roles, and alarms live in that area's Terraform module (SYS-Q03).
Accepted by: Graham Cohick (2026-11-19), Luke Campbell (2026-11-21), Ryan Fusco (2026-11-23).

#### OPS-I02: Storage resources
Status: Accepted (2026-11-23)
Consumers: all areas, database
Contract:
- **Table:** one DynamoDB table per environment, provisioned from DB-I01. Its name is passed to services as config (OPS-I01).
- **Buckets:**
  - uploads: private, and fires an event to the Bank parser
  - resumes: private, never expiring (DEL-007; an optional move to Standard-IA after 30 days is allowed), served through CloudFront OAC
  - static site: served through CloudFront

  Each area owns the key layout of its own prefix (EB-I01, DEL-I01).
Accepted by: Graham Cohick (2026-11-19), Luke Campbell (2026-11-21), Ryan Fusco (2026-11-23).

#### OPS-I03: IAM and secrets
Status: Accepted (2026-11-23)
Consumers: all areas
Contract: Each Lambda has its own role, granted only the permissions its area lists in the Requirements Intake. The only secret is the CloudFront signing key, stored in Secrets Manager and readable only by `api` and `notifier`. Job boards need no keys, and nothing is stored in git or in GitHub secrets.
Accepted by: Graham Cohick (2026-11-19), Luke Campbell (2026-11-21), Ryan Fusco (2026-11-23).

#### OPS-I04: Observability conventions
Status: Accepted (2026-11-23)
Consumers: all areas
Contract:
- **Logs:** every Lambda writes JSON logs to CloudWatch, including `sourceId` and `postingKey` (and `sub`/`docId` where relevant), so one posting can be traced from scrape to email.
- **Custom metrics (EMF):**
  - postings found
  - matches
  - PDFs rendered
  - emails sent
  - Bedrock spend per hour
- **Dashboard:** shows those metrics alongside queue depth and Lambda errors.
- **Alarms:**
  - DLQ depth above 0
  - scrape errors
  - API 5xx
  - Bedrock $/hour
  - SES bounces

  All alarms go to SNS, which emails the team.
Accepted by: Graham Cohick (2026-11-19), Luke Campbell (2026-11-21), Ryan Fusco (2026-11-23).

#### OPS-I05: Amended JDM Requirements Intake
Status: Accepted
Consumers: job-discovery-and-matching, database, delivery, web-app-and-api
Contract:
- Dispatcher, scraper and Matcher small container-image Lambdas; no browser dependency. One dispatcher schedule every 15 minutes, source poll interval default one hour; manual cooldown five minutes. Digest schedules are separate delivery resources.
- SQS scrape/match/render with DLQs; JDM produces render messages, delivery consumes. Start batch size 1, bounded receives 5, Lambda timeout 60 seconds for dispatcher/scraper and 120 seconds for Matcher, visibility 720 seconds; configure and validate these together. Values are implementation defaults, not load targets. Workers checkpoint before timeout; a large source cannot silently omit later jobs/subscribers.
- Table permissions scoped by operation: API configuration writes; dispatcher source/work/checkpoint reads and conditional updates plus enqueue; scraper HTTP egress to fixed Greenhouse API, posting/work writes and match enqueue; Matcher bank-package access, matches/work/cost transactions, render enqueue and configured Bedrock model invocation. Only authorized API commands can initiate user actions. No Greenhouse secret and no Bedrock permission for scraper.
- Config: table and queue names, poll/cooldown/lease limits, HTTP/response limits, ranking token limits/model ID/pricing version, cost caps, and work recovery page limits. No hardcoded model prices.
- Metrics/alarms: poll failures, DLQ depth, oldest pending work, budget deferral, invalid model output and estimated/actual AI cost; retain JSON correlation IDs without resume text, job bodies or raw prompts.
- Provision GSI3 and work/reservation schemas only after DB-I04 acceptance. Keep GSI1/GSI2; proposed LSI1 removal requires DB agreement before table deployment.
Accepted by: Ryan Fusco (2026-11-19), Graham Cohick (2026-11-19). Luke Campbell confirms acceptance (2026-11-21).

#### OPS-I05 amendment A: Runtime configuration for JDM-T05
Status: Accepted. Proposed by: Luke Campbell (2026-12-03). Accepted by: Ryan Fusco (2026-12-03, PR #38), Luke Campbell (2026-12-04, JDM-T05 provider), Graham Cohick (2026-12-06).
Consumers: job-discovery-and-matching, experience-bank, build-and-operation
Contract: adds runtime configuration for JDM-T05 under OPS-I01 and OPS-I05. Every field OPS-I05 already defines is unchanged.
- Both callers (the parser and Matcher) receive the same `BEDROCK_PRICING` JSON (version and regions keyed by model ID, with `input_per_1000` and `output_per_1000` in micro-USD) and an independently pinned `BEDROCK_PRICING_VERSION`.
- Terraform converts the dollar caps to integer micro-USD for `COST_CAP_USER_PER_HOUR`, `COST_CAP_PLATFORM_PER_HOUR`, and `COST_CAP_PLATFORM_PER_DAY`.

#### OPS-I05 amendment B: Jobicy discovery worker

Status: Accepted. Proposed by: Luke Campbell (2026-12-04) for operations-owner review. Accepted by: Ryan Fusco (2026-12-06), Graham Cohick (2026-12-06). Accepted by: Luke Campbell (2026-12-06). These limits bound polling and preserve the queue retry window. Reviewed against `infra/modules/ingestion/` and `infra/envs/dev/`: the minute-17 hourly schedule, batch size 1, event-source maximum concurrency 2, 120-second timeout, 720-second visibility, `discovery_lease_seconds` (180, at least 180) and `discovery_interval_seconds` (3600, at least 3600) and `log_retention_days` (14) match the text, and it is the OPS-I05 follow-up 4 and 5 that Ryan Fusco asked for under JDM-Q10. Records the
implemented discovery path under JDM-Q10. EventBridge Scheduler sends the fixed
Jobicy engineering source directly to SQS at minute 17 UTC each hour. Discovery
starts disabled. SQS invokes the 120-second scraper with batches of one and up
to two concurrent batches. The worker uses the shared dev table and its lease.

The dev root passes discovery_lease_seconds (180), discovery_interval_seconds
(3600), and log_retention_days (14) to ingestion. The interval controls the
worker's polling bucket. A longer bucket lets the worker skip hourly ticks.
The lease must outlast the Lambda timeout.

### Consumes
- **The table design:** DB-I01 from `database`.
- **Requirements from every area,** collected below.

### Requirements Intake

One row per need, citing where it came from. Rows taken from the RFC are `Proposed` until the area owner confirms them (OPS-Q07).

| Area | Need | Source | Status |
|---|---|---|---|
| web-app-and-api | **Sign-in:** Cognito user pool, hosted UI, and a public app client using the code flow with PKCE (WEB-002); the self sign-up switch and callback URLs as variables for each environment (WEB-004). **API:** API Gateway HTTP API with a JWT authorizer, CORS origins as a variable for each environment (WEB-010), and throttling values; the `api` image with no function URL (WEB-005) and a timeout under 30 seconds (WEB-011). **User pool:** look up a user in the user pool (`cognito-idp:AdminGetUser`, for a student's verified email address, WEB-T05; added 2026-12-06). **Table:** read and write on Profile, Settings, Subscription, and private Source items, `appliedAt` on matches, and queries on GSI1 and GSI3 (DB-I05, DB-I04). **Buckets:** write to `uploads/` for upload links, with the uploads bucket allowing a browser POST from the dashboard's origin (EB-018), delete through the bank package (EB-I03), and list `resume/` (WEB-007). **Queues:** send a refresh request (JDM-I01), and send regeneration work to the match queue after writing its Work record (JDM-I05, WEB-013). **CloudFront:** the static site, and `resume/` behind signed URLs, with read access to the signing key. **Alarms:** API Lambda errors and latency, with the API 5xx alarm. **CI:** the dashboard build and publish step (OPS-012). | RFC p.3–4, 7; WEB-001 to WEB-011; `web-app-and-api` review item 17 | Accepted (revised 2026-11-18). Accepted by: Graham Cohick (2026-11-18, OPS-Q07) |
| experience-bank | Uploads bucket that accepts only `.tex` through a presigned POST (EB-018: content type, 1 byte to 1 MB, 15-minute expiry; POST allowed from the dashboard's origin), with event notifications to the Bank parser; an SQS dead-letter queue as the parser's asynchronous on-failure destination (EB-021); parser Lambda with 1 asynchronous retry, a 120-second timeout, and 512 MB (EB-025; small: a Python LaTeX parser, with no OCR and no TeX install, EB-001, EB-009); Bedrock invoke permission; budget reservations through the shared package (JDM-I04, EB-017); table access for experience items | RFC p.3, 5; EB-I01; EB-017; EB-018 | Accepted. Accepted by: Ryan Fusco (2026-12-07) |
| job-discovery-and-matching | Jobicy engineering discovery worker (`services/scraper`, hourly Scheduler -> SQS -> scraper Lambda, conditional `Source META` seed, no separate dispatcher; Greenhouse tools kept local only under JDM-013); Matcher (SQS match queue/DLQ, scheduled recovery/enrollment sweep, Bedrock cost reservations under JDM-I04, `render_queue` handoff to `module.resumes` under OPS-Q14). Digest schedules stay with delivery. See OPS-I05 for permissions/configuration. | JDM-013 to JDM-015, DB-I04 rev 2, OPS-I05, OPS-Q14 | Accepted. Accepted by: Luke Campbell (2026-12-07, OPS-Q07) |
| delivery | Renderer Lambda (`renderer` image, OPS-003, with a minimal TeX distribution holding only the template's packages, compiled with shell escape off and file access restricted, DEL-002); Notifier Lambda (sends raw MIME email with attachments through SES at most once, DEL-004, DEL-018; invoked asynchronously by the Renderer for instant matches, so the Renderer role needs `lambda:InvokeFunction` on the Notifier only, DEL-021; the Notifier role reads the Profile item for the address, DB-I05, and reads `resume/` to attach the PDF to instant emails, DEL-004 — added 2026-11-23, accepted by Ryan Fusco and Graham Cohick (2026-11-23), accepted by Luke Campbell (2026-12-06) so the Notifier can attach the student's rendered PDF); hourly and daily digest schedules that trigger the Notifier (DEL-019); resumes bucket with no expiry (DEL-007); SES identity, in the sandbox with verified recipients (OPS-008); read access to the signing key; digest schedule target | RFC p.3–5; DEL-I01 | Accepted. Accepted by: Ryan Fusco (2026-12-07) |
| database | One table with the keys, GSI1, GSI2, GSI3 (no LSI), and TTL from DB-I01 and DB-I04 | RFC p.5; DB-I01; DB-I04 | Accepted (shared, 2026-12-07). Accepted by: Ryan Fusco (2026-12-07), Luke Campbell (2026-12-07), Graham Cohick (2026-12-07) |
| experience-bank | The experience bank package (EB-I03) built into the `api` image and every image that runs the parser, Matcher, or Renderer | EB-010 | Accepted. Accepted by: Ryan Fusco (2026-12-07) |
| all | Spend limits and alarms that email the team | RFC p.8 | Accepted (all areas, 2026-12-07). Accepted by: Ryan Fusco (2026-12-07), Luke Campbell (2026-12-07), Graham Cohick (2026-12-07) |

## Open Questions

**Luke's answers and reasoning (2026-11-21):**
- OPS-001/004/005/007/012: accept native state locking, one image per function, shared bases, CI checks, the monorepo and web/ publication. They keep deployment reproducible and changes independently deployable; prod remains manual.
- OPS-003: accept renderer isolation as amended by OPS-011. Greenhouse discovery has no Chromium/Playwright dependency.
- OPS-002/006/008/009/010: accept configured hourly/daily caps, the cheapest model passing agreed samples in us-east-1, verified sandbox demo recipients and the monthly budget alert. No exact model is selected without evaluation. The $50 alert is not a hard AWS cap; the daily Bedrock cap leaves limited room for other AWS charges.
- OPS-I01 to I04: Luke accepts deployment/storage contracts, least-privilege permissions and observability because every area needs a consistent operational boundary. *Ryan Fusco accepted them on 2026-11-23, so all four are Accepted.*
- OPS-Q07 and OPS-I05: confirm the amended JDM row: HTTP Greenhouse scraper, dispatcher/Matcher in ingestion, persisted recovery and delivery-owned digest schedules. Graham and Ryan have already accepted OPS-I05. The DB regeneration amendment remains separate.


**Luke’s answer to OPS-Q07 and Matcher cap handling (2026-11-18):** confirm the amended JDM intake in OPS-I05 (HTTP-only Greenhouse scraper, dispatcher/Matcher in ingestion, no Chromium, digest schedules owned by delivery). At any cost cap, persist deferred work and its next reset time, acknowledge SQS and resume via dispatcher, per Accepted JDM-006/I04. Oversized-per-cap requests are blocked configuration, not infinite retries. This avoids paid calls after budget exhaustion and queue retry storms. Other owners must still accept shared OPS-I05; this does not blanket-approve OPS-001 to OPS-010.

Answered: OPS-Q11 (OPS-012), OPS-Q01 (OPS-001), OPS-Q02 (OPS-002), OPS-Q03 (OPS-003, OPS-004), OPS-Q04 (OPS-005), OPS-Q05 (OPS-008), OPS-Q06 (OPS-006), OPS-Q08 (OPS-007), OPS-Q09 (OPS-009), OPS-Q10 (OPS-010), OPS-Q12 (OPS-T11), OPS-Q13 (all three agreed no, 2026-12-02). Each answer is Proposed until every owner accepts it.

- **OPS-Q12: Which AWS account hosts Froop, and how do teammates get access?** OPS-013 deploys one environment, and OPS-T02 bootstraps it, but no account was named.
  - *Ryan Fusco's answer (2026-11-23): Froop runs in Ryan Fusco's AWS account. How Graham Cohick and Luke Campbell get access (IAM users, roles, or SSO) will be worked out later. The instructor meeting (MQ-2026-11-19-01, on credits) may still change this.*
  - *Ryan Fusco's answer (2026-12-02): teammates get IAM users with MFA required, and use the CLI through `aws login`, with no access keys (OPS-T11 criterion 3). Credits aren't pooled (OPS-Q13), so the account stays Ryan Fusco's.*
  - *Resolved (2026-12-07): OPS-T11 is Done (2026-12-07; the task started 2026-12-02): IAM users with MFA, per Ryan Fusco's answer above. The task records an open root-user MFA waiver, which is separate from this question.*
  - Owner: Ryan Fusco (account); group (teammate access)
  - Blocks: OPS-T02 (bootstrap needs the account), and teammates running deploys or the runbook
- **OPS-Q13: Should Froop use Bedrock from a second account, to spread the cost across our credits?** The instructor pointed to Bedrock's cross-account model sharing and cross-account invocation (MQ-2026-11-19-01). Froop runs in Ryan Fusco's account (OPS-Q12), and Bedrock is its main usage-priced cost (OPS-002).
  - Using it would mean an IAM role in the second account that Froop's Lambdas assume to call Bedrock, and the cost caps (OPS-002, JDM-I04) would still count every call.
  - *Ryan Fusco's proposed answer (2026-12-02): no. Pooling credits across accounts is more setup than it saves for this version. Bedrock runs in Ryan Fusco's account, inside the existing caps (OPS-002, OPS-010).* *Graham Cohick and Luke Campbell agree (2026-12-02).* Resolved: all three agree. OPS-T11 and the parser and Matcher IAM roles don't change.
  - Owner: group
  - Blocks: nothing yet; it may change OPS-T11 and the parser and Matcher IAM roles
- **OPS-Q14: Where does the `resumes` module get the render queue?** (Answered 2026-12-06 by Luke Campbell in the JDM architecture, OPS-Q14 decision.) The Renderer (DEL-T07) consumes the render queue and its DLQ, and its event source mapping needs the queue's visibility timeout, but `infra/modules/ingestion/` (JDM-T10, Luke Campbell) doesn't output a render queue yet, so OPS-T03 can't wire `module.resumes` to it.
  - Interim (in `infra/envs/dev`, OPS-T03): a `render_queue` variable (`arn`, `dead_letter_queue_name`, `visibility_timeout_seconds`), `null` by default. The `resumes` module is composed only when it's set, together with the parser, Renderer, and Notifier images, the SES sender, and the app module. Nothing guesses a queue.
  - Agreed answer (PR #97; Luke Campbell's decision of 2026-12-06 in the JDM architecture, OPS-Q14 decision): when JDM-T10 adds the render queue (JDM-I03's queue, at least 6 times the Renderer's timeout, which the `resumes` module's `renderer_timeout_seconds` output gives) to the ingestion module's outputs as `render_queue_arn`, `render_dead_letter_queue_name`, and `render_queue_visibility_timeout_seconds`, `envs/dev` passes them and deletes the `render_queue` variable. JDM-T10 has to take `renderer_timeout_seconds` as an input or document the 960 seconds it assumes.
  - Still open until the wiring closes: it closes when JDM-T10 (PR #118, which replaced the auto-closed #101) outputs the render queue and `envs/dev` drops `var.render_queue`.
  - *Resolved (2026-12-08):* #118 added `render_queue_arn` to the ingestion outputs and `envs/dev` passes `module.ingestion[0].render_queue_arn` to the `resumes` module; JDM-T10 is Done and the Renderer consumed the queue live (AWS-40).
  - Owner: Luke Campbell (the outputs), Ryan Fusco (the wiring)
  - Blocks: deploying the Renderer, the Notifier's instant path, and the parser (all one module) to dev
- **OPS-Q15: Who emits OPS-T08's metrics, and when do services move to the logging helper?** (Proposed 2026-12-06, Ryan Fusco's agent. Accepted 2026-12-08, the proposed answer as built in #120, where the reservation package emits Bedrock spend. Accepted by: Graham Cohick (2026-12-08), Luke Campbell (2026-12-08, reported by Ryan Fusco).) OPS-T08 adds `libs/froop_logging` (JSON logs that drop tokens, email addresses, resume text, job descriptions, and prompts; EMF metrics) and a dashboard and Bedrock cap alarms that read its standard metrics, published without dimensions: `Froop/Discovery PostingsFound`, `Froop/Matcher Matches` and `InvalidRankingOutput`, `Froop/Delivery PdfsRendered` and `EmailsSent`, `Froop/Bedrock BedrockSpendMicroUsd` and `DeferredWork`. Today services print their own JSON and EMF (the scraper's `PostingsFound` has only a `FunctionName` dimension), and nothing emits Bedrock spend yet, so the cap alarms stay quiet until a caller does.
  - Proposed answer: each owner switches their services' logs and these metrics to `froop_logging` under their own tasks (no change to OPS-I04's contract). Bedrock spend is emitted once per reserved call, in micro-USD, by the reservation package (JDM-T05) or by each caller after it reserves. Luke Campbell says which.
  - Owner: Luke Campbell (Bedrock spend, discovery and Matcher metrics), Ryan Fusco (parser and delivery), Graham Cohick (API)
  - *Progress (2026-12-06, Ryan Fusco's agent, on top of OPS-T08's helper, merged in PR #88): the parser, Renderer, Notifier, and API now log through `froop_logging`; the Renderer emits `PdfsRendered` and the Notifier `EmailsSent`. The parser emits no standard metric: its reserved cost is an upper bound, not spend, so `BedrockSpendMicroUsd` waits on this question. Still to move: the dispatcher, scraper, and Matcher (Luke Campbell).*
  - Blocks: nothing; the dashboard and alarms work as soon as the metrics appear
- **OPS-Q16: Should dev pass the match queue to the API, so regeneration requests are sent at once?** (Proposed 2026-12-08, Ryan Fusco's agent, from the OPS-T14 smoke run. Proposed answer accepted by: Graham Cohick (2026-12-08), as owner of `infra/modules/app` and the API.) `infra/modules/app` takes `match_queue_url` and sets `MATCH_QUEUE_URL` on the API only when it is given (WEB-T10, DB-I04 amendment A send marker), and `module.ingestion` outputs `match_queue_url`, but `infra/envs/dev` doesn't pass one to the other. On dev the API therefore stores each regeneration command without sending its JDM-I02 reference, and the command waits for the hourly Matcher recovery (up to an hour, DB-AP16). Nothing is lost; it is only slow.
  - Proposed answer: in `infra/envs/dev`, pass `match_queue_url` and `match_queue_arn` from `module.ingestion[0]` to `module.app` (the app module already grants the API `sqs:SendMessage` on `match_queue_arn` when it is set; `ingestion` would need to output the queue ARN if it doesn't).
  - Owner: Graham Cohick (`infra/modules/app`, the API), with build-and-operation (`infra/envs/dev`)
  - Blocks: nothing; regeneration works through recovery (verified live 2026-12-08, JDM-T09 note)
  - *Implemented on branch `OPS-Q16-dev-match-queue` (2026-12-08, Ryan Fusco's agent): two lines in `infra/envs/dev/main.tf`; `module.ingestion` already outputs the ARN, and `froop-boundary` already allows `sqs:SendMessage`. Graham Cohick accepted the answer (0671eba), so PR #134 is ready. It is resolved once #134 merges and dev deploys it.*
  - *Resolved (2026-12-09, Ryan Fusco's agent): #134 merged and deployed (Deploy run 48202868869); the API has `MATCH_QUEUE_URL`, and a live regeneration with no recovery invoke finished in 5 s.*
- **OPS-Q07: Are the RFC-derived Requirements Intake rows right?** Luke Campbell and Graham Cohick need to confirm the rows for their areas.
  - *Graham Cohick confirms the `web-app-and-api` row (2026-11-18), as revised from WEB-001 to WEB-011. Its regeneration queue is pending WEB-Q03. Luke confirms his amended row in OPS-I05 (2026-11-21).*
  - *Ryan Fusco confirms the `experience-bank` and `delivery` rows and his part of the shared `database` and `all` rows (2026-12-07). Luke Campbell updated the `job-discovery-and-matching` row for deployed Jobicy discovery and confirmed the `database` and `all` rows (2026-12-07).*
  - *Graham Cohick confirms the shared `database` and `all` rows (2026-12-07), so all three owners have accepted both and no row is waiting on a confirmation.*
  - Owner: Luke Campbell, Graham Cohick
  - Blocks: OPS-I02, OPS-I03

### JDM-T12 scoped deployment review (2026-11-29)
Proposed for shared adoption under JDM-Q07. Luke authorized implementing a
container scraper, SQS queue/DLQ, Scheduler hourly at minute 17 UTC, scoped roles,
14-day log group and error/DLQ alarms in infra/modules/ingestion. It consumes the
existing shared table, ECR repository and SNS topic. No VPC or new shared store.
The new discovery workflow checks PRs without AWS and deploys only on manual
main-branch dispatch through protected environment froop-dev/OIDC. This is a
scoped rollout, not acceptance of changing OPS-005's future automatic full deploy.
Account owner must configure environment-bound OIDC trust, main-only environment
rules, boundary, existing bootstrap resources and regional concurrency quota.
The initial schedule is disabled. Runtime counts and timeouts are documented in
infra/README.md; no actual deployment or shared acceptance has occurred.

## Requests From Other Areas

Pointers to items defined in other areas that this area's owner has to act on. Answer each one where it's defined, then delete its row (see "Coordinating Across Areas" in `planning/architecture/AGENTS.md`).

| ID | Defined in | What's needed |
|---|---|---|
| OPS-T01 criterion 4; Phase 2 working agreement | `implementation-plan.md`; `AGENTS.md` in this area and in `database` | Luke Campbell: review the per-folder `AGENTS.md` requirement and the Phase 2 rules added on 2026-11-23. |
| OPS-015, OPS-T11, OPS-T12 | this file; `implementation-plan.md` | Luke Campbell (OPS-015 accepted 2026-12-06; OPS-T11 and OPS-T12 accepted 2026-12-06): review the low-cost defaults (now including "no VPC"), the account setup and teardown tasks, the `CLOUDFRONT_KEY_PAIR_ID` setting in OPS-014, and OPS-T06 criterion 5 (`moto`, no Docker) (2026-11-23). |
| JDM-Q10 | [Jobicy change requests](../job-discovery-and-matching/architecture.md#jobicy-change-requests-2026-12-01) | Luke Campbell: make conditions 1 to 3 at JDM-Q10 (Ryan Fusco accepts as an interim rollout with those conditions; Graham Cohick accepts (2026-12-06)). |

Temporary OPS-I01 deployment exception for Jobicy (JDM-Q10): the interim discovery workflow may deploy manually from main using the protected froop-dev environment with account-owner approval. Use the shared dev state. Retire this workflow's deploy job when the shared deploy workflow takes over.


### OPS-I05 proposed amendment: Matcher recovery and first enrollment
Status: Accepted (2026-12-06). Accepted by: Ryan Fusco (2026-12-06, operations co-owner), Graham Cohick (2026-12-06, see his review below). JDM-T10 owns implementation. Gate on JDM-T10: the DB-I04 recovery checkpoint item must be accepted and its DB-T02 key builder published before the worker is deployed (Ryan's condition 3).
JDM-T10 settings following Ryan's review:

- Run recovery hourly at minute 47, thirty minutes after discovery. Give Scheduler its own invoke role. Keep discovery's SQS target.
- Evaluate at most 100 table items per Scan page. For a daily sweep, configure at least ceil(expected table items / 2400) pages per hourly run, with a minimum of one. Measure completed sweep time and adjust when table size or processing time increases.
- Set the Lambda timeout to 120 seconds. Reserve the final 15 seconds for checkpointing. Bound SDK retries and stop processing before that reserve. On interruption, repeat the unfinished page. Persist LastEvaluatedKey only for completed pages and clear it after a full sweep.
- Retry Scheduler delivery twice within one hour and send exhausted delivery failures to a recovery SQS dead-letter queue. Configure Lambda asynchronous invocation separately with two function-error retries, a one-hour event age, and an on-failure destination. Alarm on visible dead-letter messages and failed delivery to the destination under OPS-I04.
- Before deployment, database owners must accept the DB-I04 recovery checkpoint item and DB-T02 must publish its key builder. Fence cursor updates against concurrent invocations. Scope worker IAM to the table reads, Scan, conditional and transactional writes, and the match queue send. JDM-T10 provisions these resources after operations review.
JDM-T02 recovers new-match work: due budget waits, bank waits with a current document, expired ranking leases and pending unsent references. Backfill calls the enrollment helper in the same worker using the existing DynamoDB posting index. It needs neither an outbound Jobicy fetch nor permission to invoke a second Lambda. Scheduler may invoke only the recovery function and send to its delivery dead-letter queue. The function's execution role may send to its configured on-failure destination.

JDM-T09 owns recovery and consumption of both regeneration command types. Proposed handoff for database and API owner review: extend DB-I04's matchQueueSentAt to regeneration work. After SQS accepts a reference, the API or recovery sender conditionally stamps the same still-pending command. A missing marker, including on older commands, makes it eligible for a later bounded scan. An uncertain send can replay the same deterministic work ID; the consumer claims it conditionally. Wire the API queue and enable the recovery sender alongside the JDM-T09 consumer. Until then, the command remains durable in DynamoDB.

**Ryan Fusco's review (2026-12-06): accepted as revised in PR #72.** Conditions 1, 2, 4 and 5 are met in the text above; condition 3 stays a gate on JDM-T10.
1. Recovery latency: at one page of 100 evaluated items per hour, a full sweep takes table size / 100 hours. Size the page budget so a sweep finishes within about a day at the expected table size, or use a sparse index holding only recoverable work.
2. Failure handling: the schedule invokes the Lambda directly. State its retry policy, a dead-letter queue for failed invocations and an alarm (OPS-I04, OPS-I05).
3. Checkpoint item: the scan cursor needs a DB-I04 item type and a key builder (DB-T02) before deployment, not only a review.
4. Schedule minute: discovery also runs at minute 17. Use a different minute (for example 47) so the two don't contend for capacity and the Bedrock budget.
5. Timeout: name the Lambda timeout and the time reserved for the checkpoint.

**Graham Cohick's review (2026-12-06): accepts the amendment as revised in PR #72 at commit 5174c68,** as operations co-owner and API owner. His three review points on that PR are answered there:
1. JDM-T02 recovers new-match work only. JDM-T09 owns recovery of both regeneration command types, using the `matchQueueSentAt` send marker (the DB-I04 amendment A extension, Proposed; the API side is PR #76).
2. A malformed row is logged by a hash of its key and skipped, so it can't stall the sweep.
3. The permissions are complete: backfill runs in the same worker with no outbound fetch and no second Lambda; the Scheduler role may invoke only the recovery function and send to its dead-letter queue; the function role may send to its on-failure destination.

This acceptance covers that text. If the amendment changes again before PR #72 merges, it needs his review again.
