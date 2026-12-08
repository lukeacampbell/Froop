"""OPS-T18: check that the Phase 3 test plans cover every task and interface.

Reads each area's `implementation-plan.md` (tasks) and `architecture.md` (interfaces) under
`planning/architecture/`, and the test plans in `planning/testing/`. It fails when:

1. a live task or interface has no case that names it on a `Covers:` line;
2. a case ID appears twice, a case `Status:` is not `Not Run`, `Pass` or `Fail`,
   or a case is `Pass` while a task it covers is not `Done`.

A task or interface counts as live unless its status says it is Superseded, Declined,
Deferred or Proposed. Ranges such as `WEB-T11 to WEB-T15` cover every ID between them.

    python scripts/check_test_plan.py        # exit 1 and one line per problem
"""
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CASE_STATUSES = {"Not Run", "Pass", "Fail"}
INACTIVE = re.compile(r"^(Superseded|Declined|Deferred|Proposed)\b", re.IGNORECASE)
TASK_HEADING = re.compile(r"^### ([A-Z]+-T\d+):")
INTERFACE_HEADING = re.compile(r"^#### ([A-Z]+-I\d+)\b(?!\s+amendment)")
CASE_HEADING = re.compile(r"^### ([A-Z]+-TC-\d+)\b")
ID = r"[A-Z]+-[TI]\d+"
RANGE = re.compile(rf"({ID})\s+to\s+({ID})")
SINGLE = re.compile(rf"\b({ID})\b")
PARTS = re.compile(r"(?P<prefix>[A-Z]+-[TI])(?P<n>\d+)$")


@dataclass
class Case:
    case_id: str
    source: str
    covers: set = field(default_factory=set)
    status: str = ""


def _expand(start, end):
    """`WEB-T11 to WEB-T15` -> WEB-T11 ... WEB-T15. Mismatched ends are taken as two single IDs."""
    a, b = PARTS.match(start), PARTS.match(end)
    if a["prefix"] != b["prefix"] or int(b["n"]) < int(a["n"]):
        return {start, end}
    width = len(a["n"])
    return {f"{a['prefix']}{n:0{width}d}" for n in range(int(a["n"]), int(b["n"]) + 1)}


def covered_ids(line):
    """Every task or interface ID a `Covers:` line names, with ranges expanded."""
    ids = set()
    for start, end in RANGE.findall(line):
        ids |= _expand(start, end)
    return ids | set(SINGLE.findall(line))


def _status_after(lines, index, stop):
    for line in lines[index + 1:]:
        if stop.match(line) or line.startswith("## "):
            return ""
        if line.startswith("Status:"):
            return line[len("Status:"):].strip()
    return ""


def read_items(text, heading):
    """{id: status} for each heading in a plan or architecture file. The first heading wins."""
    lines = text.splitlines()
    items = {}
    for i, line in enumerate(lines):
        match = heading.match(line)
        if match and match.group(1) not in items:
            items[match.group(1)] = _status_after(lines, i, re.compile(r"^#{2,4} "))
    return items


def read_cases(text, source):
    cases, current = [], None
    for line in text.splitlines():
        match = CASE_HEADING.match(line)
        if match:
            current = Case(match.group(1), source)
            cases.append(current)
        elif line.startswith("## "):
            current = None
        elif current is not None and line.startswith("Covers:"):
            current.covers |= covered_ids(line)
        elif current is not None and line.startswith("Status:") and not current.status:
            current.status = line[len("Status:"):].strip()
    return cases


def problems(tasks, interfaces, cases):
    """Every coverage and status problem, as sorted human-readable lines."""
    found = []
    covered = set().union(*(c.covers for c in cases)) if cases else set()
    for kind, items in (("task", tasks), ("interface", interfaces)):
        for item_id, status in sorted(items.items()):
            if not INACTIVE.match(status) and item_id not in covered:
                found.append(f"{item_id}: no test case names this {kind} in Covers:")
    seen = {}
    for case in cases:
        if case.case_id in seen:
            found.append(f"{case.case_id}: duplicate case ID ({seen[case.case_id]} and {case.source})")
        seen.setdefault(case.case_id, case.source)
        if case.status not in CASE_STATUSES:
            found.append(f"{case.case_id}: Status '{case.status}' is not Not Run, Pass or Fail")
        if case.status == "Pass":
            for task_id in sorted(case.covers):
                if task_id in tasks and not tasks[task_id].startswith("Done"):
                    found.append(f"{case.case_id}: Pass, but {task_id} is not Done")
    return found


def load(root=ROOT):
    tasks, interfaces, cases = {}, {}, []
    for plan in sorted((root / "planning/architecture").glob("*/implementation-plan.md")):
        tasks.update(read_items(plan.read_text(encoding="utf-8"), TASK_HEADING))
    for arch in sorted((root / "planning/architecture").glob("*/architecture.md")):
        interfaces.update(read_items(arch.read_text(encoding="utf-8"), INTERFACE_HEADING))
    for test_plan in sorted((root / "planning/testing").glob("*-test-plan.md")):
        cases += read_cases(test_plan.read_text(encoding="utf-8"), test_plan.name)
    return tasks, interfaces, cases


def main(root=ROOT):
    found = problems(*load(root))
    for line in found:
        print(line)
    print(f"{len(found)} problem(s)" if found else "Every live task and interface has a test case.")
    return 1 if found else 0


if __name__ == "__main__":
    sys.exit(main())
