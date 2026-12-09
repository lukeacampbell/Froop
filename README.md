# Froop

<!-- project-status:start -->
## Project status

**Phase 2: Implementation** (see [planning/AGENTS.md](planning/AGENTS.md)) · **Due 2026-12-09** · Updated 2026-12-09

**Where we are:** Everything is deployed to dev, and the live smoke test (2026-12-07 night) proves sign-in, upload and parse (AWS-38), the Renderer's one-page PDF behind a signed CloudFront link (AWS-41), the daily digest email, sent once (AWS-42), and bank deletion. EB-T07, DEL-T07 and WEB-T04 are Done. The account has no Bedrock quota (0 tokens per day for every model), so the Matcher ranks by keyword instead: JDM-017 Option A (keyword ranking, `JDM-T14`, #122, Done) is switched on in dev (2026-12-08, `MATCHER_RANKER=lexical`), and a live keyword-ranked match is proven (AWS-40 Done: 3 matches, ranked `lexical_v1`, rendered). Every Phase 3 test plan is approved by its owners (2026-12-08). A scripted smoke run (OPS-T14, `scripts/smoke_dev.py`) passed live on dev on 2026-12-08, including regeneration (JDM-T09 Done) and a DLQ redrive; the log privacy scan (OPS-T17) found nothing; the limits check (OPS-T16, Done) runs inside the smoke run and shows every stored posting fits (0 of 362 over the bound). The hourly discovery, Matcher recovery and digest schedules are on (AWS-36, 2026-12-08). Since #134 (OPS-Q16, deployed 2026-12-09) the API sends regeneration requests at once: a live regeneration finished in 5 s with no recovery run. An instant-mode email was sent once live (AWS-42); the daily digest's live send waits for the 2026-12-09 13:00 UTC window. The smoke run now also drives the dashboard in a headless browser (OPS-T19, Done): five screens and the PDF link, no console error or failed request. The smoke workflow runs on GitHub (AWS-51 Done, run 48212700931: every step and a no-drift plan). A pre-demo check on 2026-12-09 found every scheduled digest run failing since the schedules were enabled; #143 fixed it (deployed 04:15 UTC), and today's 13:00 UTC daily digest is the first scheduled send; OPS-T15 is Done with account-owner review enabled on froop-dev (AWS-13). On 2026-12-09 JDM-T06 (ranking sample set, #144), OPS-T10 (fresh-clone walkthrough) and OPS-T13 (every change through a PR, OPS-016 amendment E) are Done, so every active task is Done; the teardown (OPS-T12, AWS-50) is Deferred until after the course.

**Tasks** (from each area's `implementation-plan.md`)

| Area | Done | In progress | Planned | Blocked |
|---|---|---|---|---|
| Experience bank (Ryan) | 12/12 | 0 | 0 | 0 |
| Delivery (Ryan) | 8/8 | 0 | 0 | 0 |
| Web app & API (Graham) | 17/17 | 0 | 0 | 0 |
| Discovery & matching (Luke) | 13/13 | 0 | 0 | 0 |
| Database (shared) | 3/3 | 0 | 0 | 0 |
| Build & operation (shared) | 18/18 | 0 | 0 | 0 |
| **Total** | **71/71** | **0** | **0** | **0** |

The active task totals exclude the superseded dispatcher (JDM-T04), the declined external provider (JDM-T15), and the teardown (OPS-T12), Deferred until one week after grades (no later than 2027-02-23).

Every active task is Done. The dev runbook (OPS-T10) was followed from a fresh clone on 2026-12-09 (AWS-12): tests, a no-change bootstrap plan and a passing live smoke run.

**AWS deploy** (from the [deploy tracker](planning/architecture/build-and-operation/aws-deploy-tracker.md))

| Stage | Done | In progress | Blocked |
|---|---|---|---|
| Account and manual steps | 12/12 | 0 | 0 |
| GitHub settings | 6/6 | 0 | 0 |
| Code merged before first apply | 9/9 | 0 | 0 |
| Terraform applies | 11/11 | 0 | 0 |
| End-to-end smoke test | 6/7 | 1 | 0 |
| Blockers and risks resolved | 6/6 | 0 | 0 |
| **Total** | **50/51** | **1** | **0** |

The deploy totals exclude the teardown (AWS-50), Deferred with OPS-T12. AWS-42 waits only on the daily digest's live send in the 2026-12-09 13:00 UTC window.

**GitHub configuration**

Done (AWS-16). Every change, planning included, goes through a PR (OPS-016 amendment E): the main ruleset requires eight CI checks and squash merges, and planning-only PRs need no approval. Ryan reviews deployments to `froop-dev`. Optional for Luke: turn off merge commits and rebases repository-wide.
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
