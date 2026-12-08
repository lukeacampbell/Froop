"""OPS-T01: the repository layout, Terraform and Python pins, test README, and per-folder AGENTS.md.

One test per acceptance criterion. Read from the files only (no AWS, no Docker).
"""
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _code_map_folders():
    """Folder paths named in the first column of the root AGENTS.md Code Map table."""
    text = (ROOT / "AGENTS.md").read_text(encoding="utf-8")
    section = text.split("## Code Map", 1)[1].split("\n## ", 1)[0]
    folders = []
    for line in section.splitlines():
        if not line.startswith("|") or line.startswith("|---"):
            continue
        first_column = line.split("|")[1]
        for path in re.findall(r"`([^`]+/)`", first_column):
            if path not in ("libs/", "services/"):  # bare parents are prose, not folders
                folders.append(path)
    return folders


def test_criterion_1_top_level_folders():
    for top in ("services", "libs", "infra", "web"):
        assert (ROOT / top).is_dir(), f"missing top-level folder {top}/"
    # services/<name>/ is one per Lambda image: each service that builds an image has a Dockerfile.
    services = [p for p in (ROOT / "services").iterdir() if p.is_dir()]
    assert services
    for service in services:
        assert (service / "AGENTS.md").is_file() or (service / "Dockerfile").is_file(), service
    # libs/<name>/ are Python packages.
    for lib in (p for p in (ROOT / "libs").iterdir() if p.is_dir() and p.name != "__pycache__"):
        assert any(lib.glob("*.py")), f"{lib} has no Python modules"
    # Nothing else is a Lambda at the top level.
    assert (ROOT / "infra" / "modules").is_dir() and (ROOT / "infra" / "envs").is_dir()


def test_criterion_2_terraform_pinned_to_1_10_or_later():
    # A configuration is a folder with a terraform block. It pins in any one of its files
    # (backend.tf, for example, holds only the backend).
    pins = {}
    for f in (ROOT / "infra").rglob("*.tf"):
        if ".terraform" in f.parts:
            continue
        text = f.read_text(encoding="utf-8")
        if re.search(r"^\s*terraform\s*\{", text, re.M):
            pins.setdefault(f.parent, [])
        match = re.search(r'required_version\s*=\s*"([^"]+)"', text)
        if match:
            pins.setdefault(f.parent, []).append(match.group(1))
    assert pins, "no terraform block under infra/"
    for folder, constraints in pins.items():
        assert constraints, f"{folder} has no required_version"
        for constraint in constraints:
            lower = re.search(r">=\s*(\d+)\.(\d+)", constraint)
            assert lower and (int(lower.group(1)), int(lower.group(2))) >= (1, 10), (folder, constraint)
    roots = {f.relative_to(ROOT / "infra").parts[0] for f in pins}
    assert {"bootstrap", "envs", "modules"} <= roots


def test_criterion_2_python_pinned_for_every_service():
    assert (ROOT / ".python-version").read_text().strip().startswith("3.12")
    assert 'requires-python = ">=3.12,<3.13"' in (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    base = (ROOT / "libs" / "froop_runtime" / "Dockerfile").read_text(encoding="utf-8")
    assert re.search(r"^FROM public\.ecr\.aws/lambda/python:3\.12\b", base, re.M)
    for dockerfile in sorted((ROOT / "services").glob("*/Dockerfile")):
        froms = re.findall(r"^FROM\s+(\S+)", dockerfile.read_text(encoding="utf-8"), re.M)
        final = froms[-1]  # the image that ships: the last stage
        assert final == "${BASE_IMAGE}" or re.search(r"python:3\.12\b", final), (
            f"{dockerfile} final stage is {final}: neither the pinned base image nor python:3.12")


def test_criterion_3_readme_explains_how_to_run_tests():
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    assert "Running the unit tests" in readme
    assert "python scripts/run_tests.py\n" in readme or re.search(r"run_tests\.py\s+#", readme)  # all
    assert re.search(r"run_tests\.py services/\w+", readme)  # one service
    assert re.search(r"run_tests\.py libs/\w+", readme)  # one library
    for example in re.findall(r"run_tests\.py ((?:services|libs)/\w+)", readme):
        assert (ROOT / example).is_dir(), f"README example {example} doesn't exist"


def test_criterion_4_every_existing_code_map_folder_has_an_agents_md():
    folders = _code_map_folders()
    assert len(folders) >= 10, folders  # the parse found the table
    existing = [f for f in folders if (ROOT / f).is_dir()]
    assert "services/api/" in existing and "libs/froop_keys/" in existing
    missing = [f for f in existing if not (ROOT / f / "AGENTS.md").is_file()]
    assert not missing, f"Code Map folders without an AGENTS.md: {missing}"
