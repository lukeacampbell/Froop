"""OPS-T03: refuse a deploy whose plan would delete anything, unless deletes are allowed.

The dev environment is one state (OPS-001). A deploy that leaves out an input, such as
discovery's workflow, which supplies only the scraper image, would otherwise plan to
delete a module that's already deployed (the app, or later the resume services).
Deletes, including the delete half of a replacement, need `--allow-destroy`.

    terraform show -json plan.tfplan > plan.json
    python scripts/check_plan.py plan.json [--allow-destroy]
"""
import json
import sys


def deletions(plan):
    """The address of every resource the plan deletes or replaces."""
    return [change["address"] for change in plan.get("resource_changes", [])
            if "delete" in change.get("change", {}).get("actions", [])]


def main(argv):
    paths = [a for a in argv if not a.startswith("--")]
    if len(paths) != 1:
        print("usage: check_plan.py plan.json [--allow-destroy]")
        return 2
    with open(paths[0], encoding="utf-8") as f:
        deleted = deletions(json.load(f))
    if not deleted:
        print("The plan deletes nothing.")
        return 0
    for address in deleted:
        print(f"deletes {address}")
    if "--allow-destroy" in argv:
        print(f"{len(deleted)} resource(s) deleted or replaced, allowed by --allow-destroy.")
        return 0
    print(f"{len(deleted)} resource(s) would be deleted or replaced. Supply every deployed module's "
          "inputs (for example its image), or rerun with allow_destroy if the delete is intended.")
    return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
