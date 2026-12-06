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


def test_3_dev_sets_every_input_the_resumes_module_requires():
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
