"""OPS-T06: what the workflows do, checked from their text (no GitHub, no AWS, no Docker)."""
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
WORKFLOWS = ROOT / ".github" / "workflows"
CI = (WORKFLOWS / "ci.yml").read_text(encoding="utf-8")
DEPLOY = (WORKFLOWS / "deploy.yml").read_text(encoding="utf-8")


def jobs(text):
    """{job name: its text} for a workflow."""
    body = text.split("\njobs:\n", 1)[1]
    parts = re.split(r"\n  ([a-z][\w-]*):\n", "\n" + body)
    return {parts[i]: parts[i + 1] for i in range(1, len(parts), 2)}


CI_JOBS, DEPLOY_JOBS = jobs(CI), jobs(DEPLOY)


def test_1_ci_lints_python_and_terraform_formatting():
    assert "ruff check" in CI_JOBS["lint"] and "terraform fmt -check -recursive infra" in CI_JOBS["lint"]


def test_1_ci_runs_every_folders_unit_tests_and_the_dashboard_tests_when_it_changed():
    assert "python scripts/run_tests.py" in CI_JOBS["unit-tests"]
    assert "npm test" in CI_JOBS["web"] and "needs.changes.outputs.web == 'true'" in CI_JOBS["web"]


def test_1_ci_validates_and_tests_every_terraform_configuration_and_plans_dev_with_the_read_only_role():
    assert "validate" in CI_JOBS["terraform"] and "terraform -chdir=\"$dir\" test" in CI_JOBS["terraform"]
    plan = CI_JOBS["terraform-plan"]
    assert "AWS_PLAN_ROLE_ARN" in plan and "AWS_DEPLOY_ROLE_ARN" not in plan
    assert "plan -input=false -lock=false" in plan and " apply " not in plan
    assert "github.event_name == 'pull_request'" in plan


def test_1_ci_builds_the_changed_images_and_runs_the_renderers_tex_tests_in_its_image():
    assert "scripts/build_images.py" in CI_JOBS["images"]
    tex = CI_JOBS["renderer-tex-tests"]
    assert 'froop-renderer:$GITHUB_SHA' in tex and "pytest" in tex and "services/renderer" in tex
    assert "pdflatex isn't installed" in tex  # a skipped TeX test fails the job


def test_2_deploy_runs_on_a_push_to_main_only_and_there_is_no_prod_workflow():
    trigger = DEPLOY.split("\njobs:\n")[0]
    assert re.search(r"on:\n  push:\n    branches: \[main\]\n", trigger)
    assert "workflow_dispatch" not in trigger and "pull_request" not in trigger
    code = " ".join(line for line in DEPLOY.splitlines() if not line.lstrip().startswith("#"))
    assert not list(WORKFLOWS.glob("*prod*")) and "prod" not in code.lower()


def test_2_deploy_runs_the_unit_tests_before_anything_else():
    assert DEPLOY_JOBS["checks"].strip().startswith("name: Lint and unit tests") and "uses: ./.github/workflows/ci.yml" in DEPLOY_JOBS["checks"]
    assert "needs: checks" in DEPLOY_JOBS["images"]
    assert "needs: images" in DEPLOY_JOBS["terraform"] and "needs: terraform" in DEPLOY_JOBS["dashboard"]


def test_2_deploy_pushes_the_changed_images_applies_terraform_and_publishes_the_dashboard():
    assert "scripts/build_images.py" in DEPLOY_JOBS["images"] and "--push" in DEPLOY_JOBS["images"]
    terraform = DEPLOY_JOBS["terraform"]
    assert terraform.index("scripts/check_plan.py") < terraform.index("apply -input=false deploy.tfplan")
    dashboard = DEPLOY_JOBS["dashboard"]
    assert "npm run build" in dashboard and "aws s3 sync web/dist" in dashboard and "aws cloudfront create-invalidation" in dashboard
    for name in ("VITE_API_URL", "VITE_COGNITO_AUTHORITY", "VITE_COGNITO_CLIENT_ID", "VITE_COGNITO_DOMAIN"):
        assert name in dashboard


def test_2_the_dashboard_settings_come_from_outputs_dev_has():
    outputs = (ROOT / "infra/envs/dev/outputs.tf").read_text(encoding="utf-8")
    for name in re.findall(r"needs\.terraform\.outputs\.(\w+)", DEPLOY_JOBS["dashboard"]):
        assert f'output "{name}"' in outputs, name


@pytest.mark.parametrize("text", [CI, DEPLOY])
def test_3_no_aws_keys_or_secrets_are_used(text):
    assert not re.search(r"secrets\.|aws-access-key-id|aws-secret-access-key|AWS_SECRET_ACCESS_KEY|AWS_ACCESS_KEY_ID", text, re.I)


def test_3_every_job_that_reaches_aws_uses_oidc_and_the_regional_variable():
    for name, job in {**{f"ci/{k}": v for k, v in CI_JOBS.items()}, **{f"deploy/{k}": v for k, v in DEPLOY_JOBS.items()}}.items():
        if "configure-aws-credentials" not in job:
            continue
        assert "id-token: write" in job, name
        assert "aws-region: ${{ vars.AWS_REGION }}" in job, name
        assert re.search(r"role-to-assume: \$\{\{ vars\.AWS_(PLAN|DEPLOY)_ROLE_ARN \}\}", job), name


def test_3_deploy_jobs_use_the_froop_dev_environment_the_deploy_role_trusts():
    for name, job in DEPLOY_JOBS.items():
        if "configure-aws-credentials" in job:
            assert "environment: froop-dev" in job and "AWS_DEPLOY_ROLE_ARN" in job, name
    bootstrap = (ROOT / "infra/bootstrap/main.tf").read_text(encoding="utf-8")
    assert "environment:${var.deploy_environment}" in bootstrap and "pull_request" in bootstrap


def test_3_the_plan_job_uses_the_role_the_bootstrap_trusts_for_pull_requests_only():
    bootstrap = (ROOT / "infra/bootstrap/main.tf").read_text(encoding="utf-8")
    assert 'output "plan_role_arn"' in (ROOT / "infra/bootstrap/outputs.tf").read_text(encoding="utf-8")
    assert 'repo:${r}:pull_request' in bootstrap and "for r in local.repos" in bootstrap
    assert "environment:" not in CI_JOBS["terraform-plan"]


def test_5_the_unit_test_job_needs_no_aws_or_docker():
    unit = CI_JOBS["unit-tests"]
    assert "docker" not in unit.lower() and "configure-aws-credentials" not in unit and "id-token" not in unit


def test_the_variables_the_workflows_set_exist_in_dev():
    variables = (ROOT / "infra/envs/dev/variables.tf").read_text(encoding="utf-8")
    for name in re.findall(r"TF_VAR_(\w+):", DEPLOY + CI):
        assert f'variable "{name}"' in variables, name


def test_1_ruff_is_installed_at_the_version_requirements_dev_pins():
    assert "grep '^ruff==' requirements-dev.txt" in CI_JOBS["lint"]
    assert re.search(r"^ruff==\d+\.\d+\.\d+$", (ROOT / "requirements-dev.txt").read_text(encoding="utf-8"), re.M)


def test_1_the_renderer_image_is_also_checked_for_the_start_up_message():
    assert "missing required environment variable" in CI_JOBS["renderer-tex-tests"]


def test_1_the_tex_install_uses_pinned_mirrors_with_timeouts_and_a_bounded_retry():
    """The TeX job once hung on a CTAN mirror: no unbounded download, and a fallback list."""
    dockerfile = (ROOT / "services" / "renderer" / "Dockerfile").read_text(encoding="utf-8")
    install = (ROOT / "services" / "renderer" / "install-texlive.sh").read_text(encoding="utf-8")
    packages = (ROOT / "services" / "renderer" / "install-texlive-packages.sh").read_text(encoding="utf-8")
    assert "install-texlive.sh" in dockerfile and "install-texlive-packages.sh" in dockerfile
    assert "mirror.ctan.org/systems" not in dockerfile  # no unpinned download in the Dockerfile itself
    assert "https://mirrors.mit.edu/CTAN" in install and "https://ctan.math.illinois.edu" in install
    assert "timeout 120 wget" in install and "timeout 1500 perl ./install-tl" in install
    assert 'CTAN_ATTEMPTS:-2' in install and "exit 1" in install
    assert "timeout 600 tlmgr" in packages and "-ge 3" in packages


def test_6_duplicate_pr_check_lives_in_its_own_workflow_that_runs_on_edited():
    meta = (WORKFLOWS / "pr-metadata.yml").read_text(encoding="utf-8")
    assert re.search(r"types: \[opened, synchronize, reopened, edited\]", meta.split("\njobs:\n")[0])
    meta_jobs = jobs(meta)
    assert list(meta_jobs) == ["duplicate-prs"]
    assert "name: One pull request per task" in meta_jobs["duplicate-prs"]
    assert "scripts/check_duplicate_prs.py" in meta_jobs["duplicate-prs"]
    assert "duplicate-prs" not in CI_JOBS and "One pull request per task" not in CI


def test_6_ci_does_not_run_on_edited_so_no_skipped_required_checks_appear():
    trigger = CI.split("\njobs:\n")[0]
    assert "edited" not in trigger
    assert "github.event.action" not in CI


SMOKE = (WORKFLOWS / "smoke.yml").read_text(encoding="utf-8")
SMOKE_JOBS = jobs(SMOKE)
SMOKE_TRIGGER = SMOKE.split("\njobs:\n")[0]


def test_ops_t15_criterion_1_smoke_starts_by_hand_or_after_a_successful_deploy_and_never_on_a_pull_request():
    assert re.search(r"\non:\n  workflow_dispatch:\n", SMOKE_TRIGGER)
    assert re.search(r"  workflow_run:\n    workflows: \[Deploy\]\n    types: \[completed\]\n    branches: \[main\]\n", SMOKE_TRIGGER)
    assert re.search(r"^name: Deploy$", DEPLOY, re.M)  # the name workflow_run waits on
    code = "\n".join(line for line in SMOKE_TRIGGER.splitlines() if not line.lstrip().startswith("#"))
    assert "pull_request" not in code and "push:" not in code
    (job,) = SMOKE_JOBS.values()
    assert "github.event.workflow_run.conclusion == 'success'" in job
    assert "vars.SMOKE_AFTER_DEPLOY == 'true'" in job  # after-deploy runs are opt-in


def test_ops_t15_criterion_2_smoke_uses_oidc_its_own_role_and_the_froop_dev_environment():
    (job,) = SMOKE_JOBS.values()
    assert "environment: froop-dev" in job and "id-token: write" in job
    assert "role-to-assume: ${{ vars.AWS_SMOKE_ROLE_ARN }}" in job and "aws-region: ${{ vars.AWS_REGION }}" in job
    assert "AWS_DEPLOY_ROLE_ARN" not in SMOKE and "AWS_PLAN_ROLE_ARN" not in SMOKE
    bootstrap = (ROOT / "infra/bootstrap/main.tf").read_text(encoding="utf-8")
    smoke_role = bootstrap.split('resource "aws_iam_role" "smoke"', 1)[1].split("\n}\n", 1)[0]
    assert "environment:${var.deploy_environment}" in smoke_role and "pull_request" not in smoke_role
    assert 'output "smoke_role_arn"' in (ROOT / "infra/bootstrap/outputs.tf").read_text(encoding="utf-8")
    policies = (ROOT / "infra/bootstrap/policies.tf").read_text(encoding="utf-8")
    assert "role/froop-github-smoke" in policies.split("protected", 1)[1].split("]", 1)[0]  # the deploy role can't change it


def test_ops_t15_criterion_2_smoke_role_acts_only_on_dev():
    policies = (ROOT / "infra/bootstrap/policies.tf").read_text(encoding="utf-8")
    smoke = policies.split('data "aws_iam_policy_document" "smoke"', 1)[1]
    for arn in re.findall(r'"(arn:aws:(?:lambda|dynamodb|sqs|s3)[^"]*)"', smoke):
        assert "froop-dev" in arn, arn
    assert '"aws:ResourceTag/Environment"' in smoke and 'values   = ["dev"]' in smoke
    deny = smoke.split('"NeverTheKeyOrIamWrites"', 1)[1].split("\n  }", 1)[0]
    for action in ("secretsmanager:GetSecretValue", "iam:Create*", "iam:Put*", "iam:Attach*", "iam:PassRole", "iam:Update*"):
        assert f'"{action}"' in deny, action
    assert '"iam:Get*"' not in deny and '"iam:List*"' not in deny  # the read-only plan reads IAM (OPS-TC-12)
    redrive = smoke.split('"RedriveIntoTheMatchQueue"', 1)[1].split("\n  }", 1)[0]
    assert ':froop-dev-match"]' in redrive and '"sqs:SendMessage"' in redrive


def test_ops_t15_criterion_3_one_run_at_a_time_with_a_job_timeout():
    # Its own group: sharing Deploy's would let a pending smoke cancel a pending deploy.
    assert re.search(r"\nconcurrency:\n  group: froop-dev-smoke\n  cancel-in-progress: false\n", SMOKE)
    (job,) = SMOKE_JOBS.values()
    # It waits for any queued or applying deploy first: a plan taken mid-apply reports drift.
    assert job.index("Wait for any running deploy") < job.index("scripts/smoke_dev.py")
    assert "--workflow deploy.yml" in job and "actions: read" in job
    assert re.search(r"timeout-minutes: \d+", job)


def test_ops_t15_criterion_4_the_read_only_plan_runs_after_the_smoke_steps_and_fails_on_changes():
    (job,) = SMOKE_JOBS.values()
    assert job.index("scripts/smoke_dev.py") < job.index("plan -input=false -lock=false -detailed-exitcode")
    assert " apply " not in job and 'elif [ "$status" -eq 2 ]' in job


def test_ops_t15_criterion_5_the_summary_has_the_date_and_step_lines_only():
    (job,) = SMOKE_JOBS.values()
    summary = job.split("Run summary", 1)[1]
    assert "GITHUB_STEP_SUMMARY" in summary and "date -u +%Y-%m-%d" in summary
    assert "grep -hE '^(PASS|FAIL)'" in summary and "AWS-38 to AWS-43" in summary
    assert "SMOKE_EMAIL: ${{ vars.SMOKE_EMAIL }}" in job  # the address comes from the environment, never the repo


def test_ops_t15_criterion_6_smoke_stores_no_long_lived_credentials():
    assert not re.search(r"secrets\.|aws-access-key-id|aws-secret-access-key|AWS_SECRET_ACCESS_KEY|AWS_ACCESS_KEY_ID", SMOKE, re.I)
    assert not re.search(r"[\w.+-]+@[\w-]+\.[\w.]+", SMOKE.replace("actions/checkout@v4", "").replace("@v5", "").replace("@v4", "").replace("@v3", ""))


def test_ops_t19_criterion_2_only_the_smoke_workflow_runs_the_browser():
    assert "SMOKE_BROWSER: '1'" in SMOKE and "playwright install --with-deps chromium" in SMOKE
    assert "pull_request" not in SMOKE.split("\njobs:", 1)[0]
    for other in WORKFLOWS.glob("*.yml"):
        if other.name != "smoke.yml":
            text = other.read_text(encoding="utf-8")
            assert "SMOKE_BROWSER" not in text and "playwright" not in text, other.name
    assert "playwright" not in (ROOT / "requirements-dev.txt").read_text(encoding="utf-8")
