"""OPS-T07 criterion 3: fail if any IAM policy grants data access on `"Resource": "*"`.

Scans every `.tf` file under infra/ for policy statements that Allow a data action
(reading or writing the table, buckets, queues, or the secret) with `"*"` anywhere in
their resources. Both policy styles are read:
- `jsonencode` statements: the `{ ... }` blocks holding `Effect`, `Action`, `Resource`;
- `aws_iam_policy_document` blocks: `statement { ... }` with `effect` (Allow when
  omitted), `actions`, `resources`.
Other wildcard grants, such as `ecr:GetAuthorizationToken`, which AWS only allows on
`*`, aren't data access.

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
_NAME = r"[A-Za-z*]*"  # an action name, or a wildcard such as `dynamodb:Get*`
DATA_ACTIONS = re.compile(
    rf'"(dynamodb:(\*|Get|Put|Update|Delete|Query|Scan|Batch|Transact|ConditionCheck|PartiQL){_NAME}'
    rf'|s3:(\*|(Get|Put|Delete|Restore)Object{_NAME}|ListBucket{_NAME}|(Get|Put|Delete)\*)'
    rf'|sqs:(\*|SendMessage{_NAME}|ReceiveMessage|DeleteMessage{_NAME}|(Send|Receive|Delete)\*)'
    rf'|secretsmanager:(\*|GetSecretValue|Get\*)|kms:(\*|Decrypt)|\*)"')
STAR = re.compile(r'"\*"')
# jsonencode style
ALLOW = re.compile(r'\bEffect\s*=\s*"Allow"')
ACTION = re.compile(r'\bAction\s*=\s*(\[[^\]]*\]|"[^"]*")')
RESOURCE = re.compile(r'\bResource\s*=\s*(\[[^\]]*\]|"[^"]*")')
# aws_iam_policy_document style
DOC_DENY = re.compile(r'\beffect\s*=\s*"Deny"')
DOC_ACTIONS = re.compile(r'\bactions\s*=\s*(\[[^\]]*\])')
DOC_RESOURCES = re.compile(r'\bresources\s*=\s*(\[[^\]]*\])')
OPT_OUT = "iam-check: allow-wildcard"


def _without_nested(block):
    inner = block[1:-1]
    while re.search(r"\{[^{}]*\}", inner):  # ignore nested blocks such as Condition or principals
        inner = re.sub(r"\{[^{}]*\}", "", inner)
    return inner


def statements(text):
    """(start offset, block text, inner text) for each policy statement, in either style."""
    stack, found = [], []
    for i, ch in enumerate(text):
        if ch == "{":
            stack.append(i)
        elif ch == "}" and stack:
            start = stack.pop()
            block = text[start:i + 1]
            inner = _without_nested(block)
            if re.search(r"\bEffect\b", inner) or re.search(r"\bstatement\s*$", text[:start]):
                found.append((start, block, inner))
    return found


def grants_data_on_every_resource(inner):
    if re.search(r"\bEffect\b", inner):
        allowed, action, resource = ALLOW.search(inner), ACTION.search(inner), RESOURCE.search(inner)
    else:  # aws_iam_policy_document: effect defaults to Allow
        allowed, action, resource = not DOC_DENY.search(inner), DOC_ACTIONS.search(inner), DOC_RESOURCES.search(inner)
    return bool(allowed and action and resource and DATA_ACTIONS.search(action.group(1))
                and STAR.search(resource.group(1)))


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
            if not grants_data_on_every_resource(inner):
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
