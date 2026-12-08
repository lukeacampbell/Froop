"""OPS-T03 criterion 3: settings are variables, with no code change needed (checked from the .tf text)."""
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
MODULES = ROOT / "infra" / "modules"
DEV = ROOT / "infra" / "envs" / "dev"


def tf_text(folder):
    return {p: p.read_text(encoding="utf-8") for p in folder.glob("*.tf")}


def test_3_no_module_hard_codes_log_retention():
    found = 0
    for module in MODULES.iterdir():
        for path, text in tf_text(module).items():
            for value in re.findall(r"retention_in_days\s*=\s*(.+)", text):
                found += 1
                assert value.strip() == "var.log_retention_days", f"{path.relative_to(ROOT)}: {value.strip()}"
    assert found >= 5  # the API, scraper, parser, Renderer, Notifier (and lambda_role)


def test_3_every_module_with_a_log_group_declares_log_retention_days_with_the_default_of_14():
    for module in MODULES.iterdir():
        texts = "\n".join(tf_text(module).values())
        if "aws_cloudwatch_log_group" in texts:
            block = re.search(r'variable "log_retention_days" \{(.*?)\n\}', texts, re.S)
            assert block, module.name
            assert re.search(r"default\s*=\s*14", block.group(1)), module.name


def test_3_dev_passes_log_retention_days_to_every_module_that_logs():
    main = (DEV / "main.tf").read_text(encoding="utf-8")
    for name in ("app", "ingestion", "resumes"):
        block = re.search(rf'module "{name}" \{{(.*?)\n\}}', main, re.S)
        assert block, name
        assert re.search(r"log_retention_days\s*=\s*var\.log_retention_days", block.group(1)), name
    assert re.search(r'variable "log_retention_days"', (DEV / "variables.tf").read_text(encoding="utf-8"))


def test_3_every_dev_module_reads_log_retention_days():
    module_vars = "\n".join(tf_text(MODULES / "resumes").values())
    main = (DEV / "main.tf").read_text(encoding="utf-8")
    for name in ("app", "ingestion", "resumes"):
        block = re.search(rf'module "{name}" \{{(.*?)\n\}}', main, re.S)
        assert block, name
        assert re.search(r"log_retention_days\s*=\s*var\.log_retention_days", block.group(1)), name
    assert re.search(r'variable "log_retention_days"', (DEV / "variables.tf").read_text(encoding="utf-8"))


def test_3_dev_sets_every_input_the_resumes_module_requires():
    module_vars = "\n".join(tf_text(MODULES / "resumes").values())
    required = [m.group(1) for m in re.finditer(r'variable "(\w+)" \{(.*?)\n\}|variable "(\w+)" \{ type = \w+ \}', module_vars, re.S)
                if m.group(1)]
    required += re.findall(r'variable "(\w+)" \{ type = \w+ \}', module_vars)
    main = (DEV / "main.tf").read_text(encoding="utf-8")
    block = re.search(r'module "resumes" \{(.*?)\n\}', main, re.S).group(1)
    passed = set(re.findall(r"^\s*(\w+)\s*=", block, re.M))
    declared_without_default = set()
    for m in re.finditer(r'variable "(\w+)" \{(.*?)\n\}', module_vars, re.S):
        if "default" not in m.group(2):
            declared_without_default.add(m.group(1))
    declared_without_default |= set(re.findall(r'variable "(\w+)" \{ type = \w+ \}', module_vars))
    assert declared_without_default <= passed, sorted(declared_without_default - passed)


# --- OPS-T10: the manual-steps runbook ---
RUNBOOK = ROOT / "infra" / "RUNBOOK.md"


def test_t10_1_runbook_lists_every_manual_step_in_order():
    text = RUNBOOK.read_text(encoding="utf-8")
    headings = [h.lower() for h in re.findall(r"^## \d+\. (.+)$", text, re.M)]
    order = ["tools and sign-in", "bootstrap", "bedrock model access", "ses sender", "cloudfront signing key, first half", "credits",
             "github environment", "deploy through ci", "cloudfront signing key, second half", "seed the jobicy catalog",
             "turn on schedules", "redrive a dead-letter queue", "delete a student's data", "teardown", "matcher: switch to lexical",
             "matcher: seed"]
    assert len(headings) == len(order)
    assert all(h.startswith(o) for h, o in zip(headings, order)), headings
    assert "aws secretsmanager put-secret-value" in text and "AWS_PLAN_ROLE_ARN" in text and "TF_VARS_JSON" in text
    assert "aws-deploy-tracker.md" in text


def test_jdm_t14_8_runbook_step_14_documents_lexical_switch_and_rollback():
    text = RUNBOOK.read_text(encoding="utf-8")
    step = text.split("## 14.", 1)[1]
    assert '"matcher_ranker": "lexical"' in step and "TF_VARS_JSON" in step
    assert "PARSER_MAX_LEFTOVER_SECTIONS=0" in step and '"max_leftover_sections": 0' in step
    assert "Switch back" in step and "remove both" in step


def test_t10_3_runbook_says_how_to_delete_a_students_data():
    text = RUNBOOK.read_text(encoding="utf-8")
    assert "USER#<sub>" in text and "admin-delete-user" in text and "WEB-012" in text
    assert "uploads/<sub>/" in text and "resume/<sub>/" in text and "list-object-versions" in text
    step = text.split("## 12.", 1)[1].split("## 13.", 1)[0]
    # The writer race: stop the writers, wait, verify, and only then delete the user.
    order = ["admin-disable-user", "ApproximateNumberOfMessagesNotVisible", "delete-item", "delete-objects",
             "--select COUNT", "admin-delete-user"]
    positions = [step.index(word) for word in order]
    assert positions == sorted(positions)
    assert "does not delete" in step and "log_retention_days" in step
    assert "NOT inside the clone" in step
    # The parser has no queue: the proof is a time bound (token, presigned link, async retry and age) plus quiet metrics.
    assert "not** behind an SQS queue" in step and "maximum_event_age_in_seconds" in step
    assert "UPLOAD_LINK_SECONDS" in step and "ConcurrentExecutions" in step and "Invocations" in step
    assert "froop-dev-parser-dlq" in step and "T + 2 h 20 min" in step
    assert "ApproximateNumberOfMessages ApproximateNumberOfMessagesNotVisible" in step
    assert "--queue-url" in step and "froop-dev-parser`" in step
    assert step.index("ConcurrentExecutions") < step.index("delete-item")
    # More than 1,000 versions: paginate, delete in bounded batches, and fail on per-key errors.
    assert "get_paginator(\"list_object_versions\")" in step and "len(batch) == 1000" in step
    assert "1,000" in step and 'resp.get("Errors")' in step and "sys.exit" in step
    assert step.index('resp.get("Errors")') < step.index("--select COUNT")


def test_t10_runbook_marks_what_is_already_done_on_dev_and_lists_the_table_name_variable():
    text = RUNBOOK.read_text(encoding="utf-8")
    assert "Already done on dev" in text and "aws-deploy-tracker.md" in text
    for row in ("AWS-09", "AWS-10", "AWS-29", "AWS-31", "AWS-34"):
        assert row in text.split("Who does what:", 1)[0]
    assert "FROOP_TABLE_NAME" in text


def test_t10_runbook_holds_no_account_id_email_or_key():
    text = RUNBOOK.read_text(encoding="utf-8")
    assert not re.search(r"(?<!\d)\d{12}(?!\d)", text)
    assert not re.search(r"[\w.+-]+@[\w-]+\.[a-z]{2,}", text)
    assert "BEGIN PRIVATE KEY" not in text and "BEGIN RSA PRIVATE KEY" not in text
