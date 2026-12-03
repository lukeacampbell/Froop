"""OPS-T07 criterion 3: fail if any IAM policy grants data access on `"Resource": "*"`.

Scans every `.tf` file under infra/ for policy statements (the `{ ... }` blocks
holding `Effect`) that Allow a data action (reading or writing the table, buckets,
queues, or the secret) on every resource. Other wildcard grants, such as
`ecr:GetAuthorizationToken`, which AWS only allows on `*`, aren't data access.

It also fails on `aws_secretsmanager_secret_version`, which would put a secret's value in
Terraform state (OPS-T07 criterion 4): secret values are set by hand (OPS-014).

A statement can opt out with a comment `iam-check: allow-wildcard <reason>` on one
of the three lines above it, for example in a permissions boundary, whose `*` only
caps what a role's own narrower policy grants.

    python scripts/check_iam.py          # exit 1 and list each finding
"""
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA_ACTIONS = re.compile(
    r'"(dynamodb:(\*|Get|Put|Update|Delete|Query|Scan|Batch|Transact|ConditionCheck|PartiQL)[A-Za-z]*'
    r'|s3:(\*|(Get|Put|Delete|Restore)Object[A-Za-z]*|ListBucket[A-Za-z]*)'
    r'|sqs:(\*|SendMessage[A-Za-z]*|ReceiveMessage|DeleteMessage[A-Za-z]*)'
    r'|secretsmanager:(\*|GetSecretValue)|kms:(\*|Decrypt)|\*)"')
WILDCARD = re.compile(r'Resource\s*=\s*(\[\s*)?"\*"')
ALLOW = re.compile(r"Effect\s*=\s*\"Allow\"")
ACTION = re.compile(r'Action\s*=\s*(\[[^\]]*\]|"[^"]*")')
OPT_OUT = "iam-check: allow-wildcard"


def statements(text):
    """(start offset, block text) for each `{ ... }` block that contains `Effect` directly."""
    stack, found = [], []
    for i, ch in enumerate(text):
        if ch == "{":
            stack.append(i)
        elif ch == "}" and stack:
            start = stack.pop()
            block = text[start:i + 1]
            inner = block[1:-1]
            while re.search(r"\{[^{}]*\}", inner):  # ignore nested blocks such as Condition
                inner = re.sub(r"\{[^{}]*\}", "", inner)
            if "Effect" in inner:
                found.append((start, block, inner))
    return found


def findings(root=ROOT):
    problems = []
    for path in sorted((root / "infra").rglob("*.tf")):
        if ".terraform" in path.parts:
            continue
        text = path.read_text(encoding="utf-8")
        for match in re.finditer(r'resource\s+"aws_secretsmanager_secret_version"', text):
            line = text.count("\n", 0, match.start()) + 1
            problems.append(f"{path.relative_to(root).as_posix()}:{line}: a secret's value would be in Terraform state")
        for start, block, inner in statements(text):
            action = ACTION.search(inner)
            if not (ALLOW.search(inner) and WILDCARD.search(inner) and action and DATA_ACTIONS.search(action.group(1))):
                continue
            line = text.count("\n", 0, start) + 1
            above = "\n".join(text.splitlines()[max(0, line - 4):line])
            if OPT_OUT in above or OPT_OUT in block:
                continue
            problems.append(f"{path.relative_to(root).as_posix()}:{line}: data access on \"Resource\": \"*\"")
    return problems


def main():
    problems = findings()
    for problem in problems:
        print(problem)
    if problems:
        print(f"{len(problems)} IAM statement(s) grant data access on every resource (OPS-T07 criterion 3).")
        return 1
    print("No IAM statement grants data access on \"Resource\": \"*\".")
    return 0


if __name__ == "__main__":
    sys.exit(main())
