"""OPS-T18: the test-plan coverage check (criteria 1 to 3)."""
import textwrap

import check_test_plan as ctp


def write(root, path, text):
    target = root / path
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(textwrap.dedent(text), encoding="utf-8")


def repo(tmp_path, *, cases, plan_status="Done (2026-12-08)"):
    write(tmp_path, "planning/architecture/area/implementation-plan.md", f"""\
        ### AB-T01: First task
        Acceptance criteria:
        1. something
        Status: {plan_status}

        ### AB-T02: Second task
        Status: Planned (2026-12-08)

        ### AB-T03: Old task
        Status: Superseded (2026-12-08) by AB-T02.
        """)
    write(tmp_path, "planning/architecture/area/architecture.md", """\
        #### AB-I01: A contract
        Status: Accepted
        #### AB-I01 amendment A: A change
        Status: Accepted
        #### AB-I02: A deferred contract
        Status: Deferred to v2
        """)
    write(tmp_path, "planning/testing/area-test-plan.md", cases)
    return tmp_path


COVERED = textwrap.dedent("""\
    ### AB-TC-01: Both tasks
    Covers: AB-T01 to AB-T02, AB-I01
    Status: Not Run
    """)


def run(root):
    return ctp.problems(*ctp.load(root))


def test_ops_t18_criterion_1_passes_when_every_live_task_and_interface_is_covered(tmp_path):
    # Ranges expand; superseded tasks, deferred interfaces and amendments need no case of their own.
    assert run(repo(tmp_path, cases=COVERED)) == []


def test_ops_t18_criterion_1_reports_an_uncovered_task_and_interface(tmp_path):
    found = run(repo(tmp_path, cases="""\
        ### AB-TC-01: Only the first
        Covers: AB-T01 (criteria 1 to 3)
        Status: Not Run
        """))
    assert found == ["AB-T02: no test case names this task in Covers:",
                     "AB-I01: no test case names this interface in Covers:"]


def test_ops_t18_criterion_2_duplicate_ids_and_bad_status(tmp_path):
    found = run(repo(tmp_path, cases=COVERED + textwrap.dedent("""\

        ### AB-TC-01: Same ID again
        Covers: AB-T01
        Status: Passed
        """)))
    assert "AB-TC-01: duplicate case ID (area-test-plan.md and area-test-plan.md)" in found
    assert "AB-TC-01: Status 'Passed' is not Not Run, Pass or Fail" in found


def test_ops_t18_criterion_2_pass_needs_every_covered_task_done(tmp_path):
    cases = """\
        ### AB-TC-01: Both tasks
        Covers: AB-T01 to AB-T02, AB-I01
        Status: Pass
        """
    assert run(repo(tmp_path, cases=cases)) == ["AB-TC-01: Pass, but AB-T02 is not Done"]
    assert run(repo(tmp_path, cases=cases.replace("AB-T01 to AB-T02", "AB-T01"), plan_status="In Progress")) == [
        "AB-T02: no test case names this task in Covers:", "AB-TC-01: Pass, but AB-T01 is not Done"]


def test_ops_t18_ranges_and_single_ids():
    assert ctp.covered_ids("Covers: WEB-T11 to WEB-T15, WEB-TC-15") == {f"WEB-T{n}" for n in range(11, 16)}
    assert ctp.covered_ids("Covers: DB-T02 (criteria 1 to 5), DB-I01 to DB-I03") == {"DB-T02", "DB-I01", "DB-I02", "DB-I03"}


def test_ops_t18_criterion_3_the_repository_plans_pass(capsys):
    # Runs in CI with the other scripts/ tests, so a new task without a case fails the build.
    assert ctp.main() == 0, capsys.readouterr().out
