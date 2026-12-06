# Froop

Job discovery now has a working local Jobicy collector: one shared engineering
feed, resumable pagination, persistent deduplication, and a quiet initial baseline.
See [setup, output examples, decisions, and next steps](services/scraper/README.md).

The DynamoDB worker, Lambda container, SQS retry path, hourly schedule and Terraform
deployment configuration are implemented and locally tested. See the
[AWS setup and deployment runbook](infra/README.md). Nothing is deployed yet.

Greenhouse tools and catalog data live separately on `feature/JDM-T01-greenhouse-local`; they are not included on this branch. Resume matching, PDF generation,
and email delivery are not connected yet.

Owner-specific [Jobicy planning requests](planning/architecture/job-discovery-and-matching/architecture.md#jobicy-change-requests-2026-12-01) are recorded for teammate review.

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
