"""DB-T02 criterion 5: other areas build keys with the key builders, never by formatting them by hand.

Scans every non-test Python file under services/ and libs/ (except libs/froop_keys, and
libs/experience_bank, whose DOC# rule has its own test) for a string literal or f-string
that contains a key prefix such as `USER#` or `MATCH#`. The prefixes are read from
keys.py itself, so a new builder is covered without editing this file.
"""
import ast
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
KEYS = Path(__file__).with_name("keys.py")
SKIPPED_FOLDERS = {ROOT / "libs" / "froop_keys", ROOT / "libs" / "experience_bank"}
PREFIX = re.compile(r"\b([A-Z][A-Z0-9]*)#")

# (path from the repository root, the literal) -> why it's allowed. Keep this short.
# Each entry reads a key apart (the sub or posting key out of a PK or SK); none builds a key.
# froop_keys has no parser for that yet, so each is a TODO for its owner.
ALLOWED = {
    ("services/api/froop_api/matches.py", "MATCH#"):
        "TODO: Graham Cohick to move to key builders (parses the posting key out of a match SK)",
    ("services/matcher/discovery_fanout.py", "USER#"):
        "TODO: Luke Campbell to move to key builders (parses the sub out of a PK)",
    ("services/matcher/match_dispatch.py", "USER#"):
        "TODO: Luke Campbell to move to key builders (parses the sub out of a PK)",
    ("services/notifier/digest.py", "USER#"):
        "TODO: Ryan Fusco to move to key builders (parses the sub out of a PK)",
}


def key_prefixes():
    """The prefixes the builders in keys.py use, such as USER, MATCH, and COST."""
    found = set()
    for node in ast.walk(ast.parse(KEYS.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            found.update(PREFIX.findall(node.value))
    return found


def is_test_file(path):
    return path.name.startswith("test_") or path.name == "conftest.py" or "tests" in path.parts


def python_files():
    for top in ("services", "libs"):
        for path in sorted((ROOT / top).rglob("*.py")):
            if is_test_file(path) or any(folder in path.parents for folder in SKIPPED_FOLDERS):
                continue
            if any(part in (".venv", "venv", "node_modules", "__pycache__") for part in path.parts):
                continue
            yield path


def hand_built_key_literals(source, prefixes):
    """[(line, literal)] for each non-docstring string that contains `PREFIX#`."""
    tree = ast.parse(source)
    docstrings = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
            first = node.body[0] if node.body else None
            if isinstance(first, ast.Expr) and isinstance(first.value, ast.Constant):
                docstrings.add(id(first.value))
    hits = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and isinstance(node.value, str) and id(node) not in docstrings:
            for prefix in PREFIX.findall(node.value):
                if prefix in prefixes:
                    hits.append((node.lineno, node.value))
                    break
    return hits


def test_5_the_prefix_list_comes_from_the_builders():
    prefixes = key_prefixes()
    assert {"USER", "SOURCE", "POSTING", "MATCH", "WORK", "SUB", "REGENREQ", "COSTRES", "COST", "DOC", "PENDING",
            "DIGEST", "SYSTEM", "RECOVERY"} <= prefixes


def test_5_the_scan_flags_hand_formatted_keys():
    prefixes = key_prefixes()
    bad = ['key = "USER#" + sub', 'key = f"USER#{sub}"', 'key = f"MATCH#{k}"', 'x = "POSTING#abc"',
           'x = "WORK#1"', 'x.removeprefix("USER#")']
    for source in bad:
        assert hand_built_key_literals(source, prefixes), source
    ok = ['"""A docstring about USER# keys."""', 'x = "user#"', 'x = "CATALOG"', 'x = "not a key: #1"',
          'from froop_keys import user_pk; x = user_pk(sub)']
    for source in ok:
        assert not hand_built_key_literals(source, prefixes), source


def test_5_no_other_area_hand_builds_a_key():
    prefixes = key_prefixes()
    found = {}
    for path in python_files():
        relative = path.relative_to(ROOT).as_posix()
        for line, literal in hand_built_key_literals(path.read_text(encoding="utf-8"), prefixes):
            found.setdefault((relative, literal), []).append(line)
    assert found.keys() <= ALLOWED.keys(), (
        "Hand-formatted DynamoDB keys (use froop_keys): "
        + "; ".join(f"{p}:{lines} {lit!r}" for (p, lit), lines in found.items() if (p, lit) not in ALLOWED))


def test_5_every_allowlist_entry_is_still_needed_and_has_a_reason():
    prefixes = key_prefixes()
    seen = set()
    for path in python_files():
        relative = path.relative_to(ROOT).as_posix()
        seen |= {(relative, lit) for _, lit in hand_built_key_literals(path.read_text(encoding="utf-8"), prefixes)}
    for entry, reason in ALLOWED.items():
        assert reason.strip(), entry
        assert entry in seen, f"{entry} no longer needs its allowlist entry: remove it"
