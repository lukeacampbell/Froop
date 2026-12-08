"""OPS-T06: fail a pull request that duplicates another open pull request's task.

Two agents opened PRs for tasks that already had open drafts. A PR is a duplicate when another
open PR has a head branch or title that starts with the same task ID (`EB-T12-slug`,
`OPS-T01-T02-slug` for several tasks, or `EB-T12: ...`).

Legitimate cases pass:
- stacked: this PR's base branch is the other PR's head branch;
- follow-up or parallel work: this PR's body has a line `Related PRs: #12, #15` naming every one.

    python scripts/check_duplicate_prs.py 91          # a PR number (CI sets GH_TOKEN)
    python scripts/check_duplicate_prs.py --task EB-T12   # local: who else has this task open?
"""
import json
import re
import subprocess
import sys

TASKS = re.compile(r"^([A-Z]+-T\d+(?:-T\d+)*)\b")
COMMENT = re.compile(r"<!--.*?-->", re.S)
RELATED = re.compile(r"^\s*Related PRs?:(.*)$", re.I | re.M)


def task_ids(text):
    """The task IDs a branch name or title starts with: 'OPS-T01-T02-x' is OPS-T01 and OPS-T02."""
    match = TASKS.match(text or "")
    if not match:
        return set()
    prefix = match.group(1).split("-T")[0]
    return {f"{prefix}-T{n}" for n in match.group(1).split("-T")[1:]}


def pr_tasks(pr):
    return task_ids(pr["head"]["ref"]) | task_ids(pr.get("title"))


def related_numbers(body):
    return {int(n) for line in RELATED.findall(COMMENT.sub("", body or "")) for n in re.findall(r"#(\d+)", line)}


def duplicates(prs, number=None, tasks=None):
    """Open PRs (not `number`) that share a task with the current PR, minus the ones it stacks on
    or names in `Related PRs:`. `prs` is the list GitHub returns for open pull requests."""
    current = next((p for p in prs if p["number"] == number), None)
    base, allowed = None, set()
    if current is not None:
        tasks = pr_tasks(current)
        base = current["base"]["ref"]
        allowed = related_numbers(current.get("body"))
    return [p for p in prs
            if p["number"] != number and pr_tasks(p) & set(tasks or ())
            and p["head"]["ref"] != base and p["number"] not in allowed]


def open_prs():
    out = subprocess.run(
        ["gh", "api", "--paginate", "--jq", ".[]", "repos/{owner}/{repo}/pulls?state=open&per_page=100"],
        check=True, capture_output=True, text=True).stdout
    return [json.loads(line) for line in out.splitlines() if line.strip()]


def main(argv):
    if len(argv) == 2 and argv[0] == "--task":
        number, tasks = None, {argv[1]}
    elif len(argv) == 1 and argv[0].isdigit():
        number, tasks = int(argv[0]), None
    else:
        print("usage: check_duplicate_prs.py <pr-number> | --task <TASK-ID>")
        return 2
    prs = open_prs()
    if number is not None and not any(p["number"] == number for p in prs):
        print(f"PR #{number} is not open; nothing to check.")
        return 0
    found = duplicates(prs, number, tasks)
    if not found:
        print("No other open pull request is for the same task.")
        return 0
    print("Other open pull requests are for the same task:")
    for p in found:
        print(f"  #{p['number']} {p['head']['ref']}: {p.get('title')}")
    print("Work on one PR per task. If this one is a follow-up, add a line to its description:")
    print("  Related PRs: " + ", ".join(f"#{p['number']}" for p in found))
    print("A PR stacked on another one (its base branch is that PR's branch) passes without it.")
    return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
