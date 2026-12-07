# infra/envs

One folder per environment. Only `dev/` exists: Froop has no prod (OPS-013).

- **Area:** build-and-operation (shared)
- **Owner:** all three owners
- **Tasks:** OPS-T03
- **Provides:** OPS-I01 (the environment's outputs and the variables each module receives)
- **Consumes:** every module in `infra/modules/` (data, ops, app, ingestion, resumes)
- **Read first:** the root `AGENTS.md`, then `planning/architecture/build-and-operation/AGENTS.md`, `implementation-plan.md` (OPS-T03), `architecture.md` (Interfaces), and `aws-deploy-tracker.md`.
- **Rules:** applied only by `deploy.yml` (OPS-T11 criterion 4). Settings come from variables (`TF_VARS_JSON` in CI) and are never hard-coded. Region `us-east-1` only.
- **Tests:** Terraform tests only (`infra/envs/dev/tests/*.tftest.hcl`, mocked provider, no real AWS), not `scripts/run_tests.py`. Run what `.github/workflows/ci.yml` runs: `terraform -chdir=infra/envs/dev init -backend=false -input=false`, then `terraform -chdir=infra/envs/dev validate`, then `terraform -chdir=infra/envs/dev test`.
