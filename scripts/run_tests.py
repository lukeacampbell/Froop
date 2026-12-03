"""Run unit tests one folder at a time (OPS-T01).

    python scripts/run_tests.py                    # every folder with tests
    python scripts/run_tests.py libs/froop_keys    # one or more folders

Each folder runs in its own pytest process. Services reuse module names such as
handler.py, which would clash if they were imported into one process.
"""
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
NO_TESTS_COLLECTED = 5


def folders_with_tests():
    found = []
    for parent in ("libs", "services"):
        for folder in sorted((ROOT / parent).iterdir()):
            if folder.is_dir() and any(folder.rglob("test_*.py")):
                found.append(folder.relative_to(ROOT).as_posix())
    return found


def main(argv):
    targets = argv or folders_with_tests()
    failed = []
    for target in targets:
        print(f"== {target}", flush=True)
        code = subprocess.call([sys.executable, "-m", "pytest", target], cwd=ROOT)
        if code not in (0, NO_TESTS_COLLECTED):
            failed.append(target)
    if failed:
        print("Failed: " + ", ".join(failed))
        return 1
    print(f"All {len(targets)} folder(s) passed.")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
