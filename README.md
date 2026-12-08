# Froop

<!-- project-status:start -->
## Project status

**Phase 2: Implementation** (see [planning/AGENTS.md](planning/AGENTS.md)) · **Due 2026-12-09** · Updated 2026-12-07 (night)

**Where we are:** Dev is deployed through `deploy.yml`, and sign-in through the hosted UI with a call to `GET /me` works end to end; sign-in and the API (WEB-T02, WEB-T03), the bootstrap (OPS-T02), the Terraform modules (OPS-T03) and the IAM roles and signing-key secret (OPS-T07) are checked Done against dev. Also live: the dashboard at its CloudFront URL, the data and ops resources, and the Jobicy scraper, whose first pass has seeded the catalog (its hourly schedule stays off). The parser, Renderer, Notifier and Matcher are now deployed (Deploy run 47964049293, JDM-T10 #118; all schedules still off). The live smoke test ran on 2026-12-07: sign-in, upload and parse, subscription and deletion passed (AWS-37, AWS-38), but the Matcher made no match because Bedrock refuses every call (the account's Nova Micro quotas read 0; a quota increase is the likely fix, AWS-40). With a contract-fixture render request instead, the Renderer produced a one-page PDF whose signed link returns it (AWS-41), and the daily digest sent exactly one email (AWS-42; instant mode not run). The Matcher was the critical path to an end-to-end demo: its ranking (JDM-T06, #50), enrollment backfill (JDM-T13, #51), match creation (JDM-T07, #105) and render payload delivery (JDM-T08, #117) are merged, and its infrastructure and render queue (JDM-T10, #118) are in review.

**Tasks** (from each area's `implementation-plan.md`)

| Area | Done | In progress | Planned | Blocked |
|---|---|---|---|---|
| Experience bank (Ryan) | 11/12 | 1 | 0 | 0 |
| Delivery (Ryan) | 7/8 | 1 | 0 | 0 |
| Web app & API (Graham) | 15/17 | 2 | 0 | 0 |
| Discovery & matching (Luke) | 4/13 | 6 | 0 | 3 |
| Database (shared) | 3/3 | 0 | 0 | 0 |
| Build & operation (shared) | 6/13 | 6 | 0 | 1 |
| **Total** | **46/66** | **16** | **0** | **4** |

Many "In progress" tasks have their code merged and wait only on a deployed check before they're marked Done. The dev runbook (OPS-T10) is merged in #81 and waits on a teammate following it from a fresh clone (AWS-12).

**AWS deploy** (from the [deploy tracker](planning/architecture/build-and-operation/aws-deploy-tracker.md))

| Stage | Done | In progress | Blocked |
|---|---|---|---|
| Account and manual steps | 10/12 | 2 | 0 |
| GitHub settings | 2/5 | 2 | 0 |
| Code merged before first apply | 6/9 | 3 | 0 |
| Terraform applies | 10/11 | 0 | 0 |
| End-to-end smoke test | 3/7 | 4 | 0 |
| Blockers and risks resolved | 5/7 | 0 | 1 |
| **Total** | **36/51** | **11** | **1** |

**Blocking the demo**

| Blocker | Owner | Unblocks |
|---|---|---|
| Bedrock Nova Micro quotas read 0 on the account (the Matcher gets ThrottlingException) | Ryan | AWS-40 to AWS-42, the demo |
| Make `ci.yml` a required check on `main` | Luke | OPS-T06 and OPS-T13 Done |
<!-- project-status:end -->

How Froop is tested, layer by layer, and the draft Phase 3 test plans: [planning/testing/AGENTS.md](planning/testing/AGENTS.md).

Froop finds internship postings from the Jobicy feed and builds a tailored one-page LaTeX resume for each match, using only the student's own words. The design lives in [planning/](planning/); the AWS rollout is tracked in the [deploy tracker](planning/architecture/build-and-operation/aws-deploy-tracker.md). For the local Jobicy collector, see [services/scraper/README.md](services/scraper/README.md); for the infrastructure, see [infra/README.md](infra/README.md).

## Running the unit tests

Python 3.12 (`.python-version`) and Terraform 1.14 (`infra/.terraform-version`, at least 1.10).

```sh
python -m pip install -r requirements-dev.txt
python scripts/run_tests.py                       # every folder that has tests
python scripts/run_tests.py services/scraper      # one service
python scripts/run_tests.py libs/froop_keys       # one library
```

Unit tests need no AWS account, network, or Docker. AWS is faked with `moto`, and DynamoDB tests build their table from `infra/modules/data/table.json` through `froop_keys.testing`. See "Rules for unit-testable, independent work" in `AGENTS.md`.

Turn on the git hooks once per clone: `git config core.hooksPath .githooks`.


## Building the images

Every Lambda is a container image built `FROM` one shared base image (`libs/froop_runtime`, OPS-T05), tagged with the full commit SHA. Needs Docker; the unit tests don't.

```sh
python scripts/build_images.py                     # the base image, then every image, tagged froop-<name>:<HEAD sha>
python scripts/build_images.py --only api scraper  # some images
python scripts/build_images.py --dry-run           # print the docker commands only
```

Each Dockerfile sets `CMD` (its handler entry point) and `FROOP_REQUIRED_ENV`: the variables the function can't run without. A function with one missing fails at start-up and names it.

## CI and deploys

`.github/workflows/ci.yml` runs on every pull request: lint (`ruff` for errors that break code, `terraform fmt`), every folder's unit tests, the dashboard's checks when it changed, `terraform validate` and `terraform test`, dev's plan with the read-only role, a build of each changed image, and the Renderer's TeX tests inside its image. `.github/workflows/deploy.yml` runs on every push to `main`: the same checks, then the changed images, `terraform apply` for dev (the only environment), and the dashboard. Both reach AWS only through OIDC; the repository variables they read are listed in `infra/bootstrap/README.md`.
