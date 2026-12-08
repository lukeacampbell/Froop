# .github/workflows

The CI and deploy workflows: `ci.yml` (checks on every pull request and push to `main`), `deploy.yml` (deploys dev on every push to `main`), `api-types.yml`, `discovery.yml`, and `smoke.yml` (OPS-T15: the live smoke run on dev, by hand or after a successful Deploy; never on a pull request).

- **Area:** build-and-operation (shared). `discovery.yml` is job-discovery-and-matching's (Luke Campbell, JDM-T12).
- **Owner:** all three owners
- **Tasks:** OPS-T06, OPS-T13, WEB-T16
- **Provides:** the CI checks and the dev deploy (OPS-005, OPS-013, OPS-016)
- **Consumes:** OPS-I01 (the Terraform environment and its outputs), OPS-I02 (images and the deployment contract), and the GitHub OIDC roles from `infra/bootstrap` (OPS-T02)
- **Read first:** the root `AGENTS.md`, then `planning/architecture/build-and-operation/AGENTS.md`, `implementation-plan.md` (OPS-T06), `architecture.md` (Interfaces), and `aws-deploy-tracker.md` before any change that affects a deploy.
- **Rules:** AWS only through OIDC, never a secret or access key. Region `us-east-1`, from the `AWS_REGION` variable.
- **Tests:** `python scripts/run_tests.py scripts` (`scripts/test_workflows.py` checks these files).
