"""OPS-T06: the duplicate-PR guard, on made-up pull request lists (no GitHub, no network)."""
from check_duplicate_prs import duplicates, task_ids


def pr(number, head, title="x", base="main", body=""):
    return {"number": number, "head": {"ref": head}, "title": title, "base": {"ref": base}, "body": body}


def numbers(found):
    return [p["number"] for p in found]


def test_task_ids_from_branches_and_titles():
    assert task_ids("EB-T12-parser-fix") == {"EB-T12"}
    assert task_ids("OPS-T01-T02-shared") == {"OPS-T01", "OPS-T02"}
    assert task_ids("EB-T12: parse") == {"EB-T12"}
    assert task_ids("fix/12-thing") == set() and task_ids(None) == set()
    assert task_ids("EB-T120-x") == {"EB-T120"}


def test_another_open_pr_for_the_same_task_is_a_duplicate():
    prs = [pr(1, "EB-T12-first"), pr(2, "EB-T12-second")]
    assert numbers(duplicates(prs, 2)) == [1]


def test_a_title_match_counts_even_when_the_branch_differs():
    prs = [pr(1, "work", title="EB-T12: parse"), pr(2, "EB-T12-second")]
    assert numbers(duplicates(prs, 2)) == [1]


def test_a_stacked_pr_passes():
    prs = [pr(1, "EB-T12-first"), pr(2, "EB-T12-second", base="EB-T12-first")]
    assert duplicates(prs, 2) == []


def test_related_prs_line_naming_every_duplicate_passes():
    prs = [pr(1, "EB-T12-a"), pr(3, "EB-T12-b"), pr(2, "EB-T12-c", body="Intro\nRelated PRs: #1, #3\n")]
    assert duplicates(prs, 2) == []


def test_related_prs_line_missing_one_still_fails():
    prs = [pr(1, "EB-T12-a"), pr(3, "EB-T12-b"), pr(2, "EB-T12-c", body="Related PRs: #1")]
    assert numbers(duplicates(prs, 2)) == [3]


def test_a_different_task_passes():
    assert duplicates([pr(1, "EB-T11-a"), pr(2, "EB-T12-b")], 2) == []


def test_multi_task_branch_overlaps_on_any_task():
    prs = [pr(1, "OPS-T08-logging"), pr(2, "OPS-T08-T09-both")]
    assert numbers(duplicates(prs, 2)) == [1]
    assert numbers(duplicates(prs, 1)) == [2]


def test_local_task_lookup_lists_every_open_pr_for_it():
    prs = [pr(1, "EB-T12-a"), pr(2, "EB-T11-b"), pr(3, "EB-T12-c")]
    assert numbers(duplicates(prs, None, {"EB-T12"})) == [1, 3]


def test_the_template_hint_comment_does_not_count_as_naming_prs():
    hint = "Related PRs: <!-- none. Write \"Related PRs: #1\" for a follow-up. -->"
    prs = [pr(1, "EB-T12-a"), pr(2, "EB-T12-b", body=hint)]
    assert numbers(duplicates(prs, 2)) == [1]
