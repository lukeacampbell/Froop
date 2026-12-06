"""OPS-T05 criterion 3: a missing variable stops a function at start-up with a clear message."""
import subprocess
import sys
from pathlib import Path

import pytest

import froop_runtime

REPO = Path(__file__).resolve().parents[2]


def test_3_all_declared_variables_present_passes():
    env = {"FROOP_REQUIRED_ENV": "TABLE_NAME, RESUMES_BUCKET", "TABLE_NAME": "t", "RESUMES_BUCKET": "b"}
    froop_runtime.check(env)


def test_3_a_missing_variable_fails_with_its_name_and_a_hint():
    env = {"FROOP_REQUIRED_ENV": "TABLE_NAME,SCRAPE_QUEUE_URL", "TABLE_NAME": "t"}
    with pytest.raises(RuntimeError) as err:
        froop_runtime.check(env)
    assert "SCRAPE_QUEUE_URL" in str(err.value)
    assert "TABLE_NAME," not in str(err.value).split("variable(s):")[1].split(".")[0]
    assert "Terraform" in str(err.value)


def test_3_an_empty_variable_counts_as_missing_and_every_missing_one_is_named():
    env = {"FROOP_REQUIRED_ENV": "A,B,C", "A": "", "B": "  ", "C": "x"}
    assert froop_runtime.missing_names(env) == ["A", "B"]


def test_3_the_message_never_contains_a_value():
    env = {"FROOP_REQUIRED_ENV": "A,B", "A": "secret-value-1"}
    assert "secret-value-1" not in froop_runtime.startup_message(froop_runtime.missing_names(env))


def test_3_nothing_declared_means_nothing_required():
    froop_runtime.check({})
    assert froop_runtime.required_names({"FROOP_REQUIRED_ENV": " , ,"}) == []


def run_startup_check(env):
    # What entrypoint.sh runs (`python -m froop_runtime`), in a clean environment.
    return subprocess.run([sys.executable, "-m", "froop_runtime"], cwd=REPO / "libs", env=env,
                          capture_output=True, text=True)


def test_3_the_start_up_command_exits_1_and_prints_the_message_when_a_variable_is_missing():
    done = run_startup_check({"FROOP_REQUIRED_ENV": "TABLE_NAME"})
    assert done.returncode == 1
    assert "missing required environment variable(s): TABLE_NAME" in done.stderr


def test_3_the_start_up_command_exits_0_when_configuration_is_complete():
    assert run_startup_check({"FROOP_REQUIRED_ENV": "TABLE_NAME", "TABLE_NAME": "t"}).returncode == 0


def test_3_the_entrypoint_runs_the_check_before_handing_over_to_the_lambda_runtime():
    lines = [ln.strip() for ln in (REPO / "libs/froop_runtime/entrypoint.sh").read_text().splitlines()
             if ln.strip() and not ln.startswith("#")]
    assert lines.index("python -m froop_runtime") < lines.index('exec /lambda-entrypoint.sh "$@"')
    assert "set -e" in lines


def test_1_the_base_image_prunes_tests_and_fixtures_but_keeps_the_code(tmp_path):
    from froop_runtime.prune import prune

    for relative in ("froop_keys/keys.py", "froop_keys/test_keys.py", "froop_budget/__init__.py",
                     "froop_budget/README.md", "experience_bank/bank.py", "experience_bank/conftest.py",
                     "experience_bank/samples/clean.tex", "experience_bank/contracts/README.md"):
        path = tmp_path / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("x")
    prune(tmp_path)
    left = sorted(p.relative_to(tmp_path).as_posix() for p in tmp_path.rglob("*") if p.is_file())
    assert left == ["experience_bank/bank.py", "froop_budget/__init__.py", "froop_keys/keys.py"]
