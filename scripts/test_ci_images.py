"""OPS-T06 criterion 2: build and push only the changed images, and pin what Terraform deploys by digest."""
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import ci_images  # noqa: E402

NAMES = ["api", "notifier", "parser", "renderer", "scraper"]
SHA = "a" * 40
T0 = datetime(2026, 12, 1, tzinfo=timezone.utc)


class NotFound(Exception):
    pass


class FakeEcr:
    """Just the part of the ECR client that ci_images uses: describe_images."""

    class exceptions:
        RepositoryNotFoundException = NotFound

    def __init__(self, repositories):
        self.repositories = repositories  # {"froop-api": [(digest, tags, minutes)]}

    def describe_images(self, repositoryName):
        if repositoryName not in self.repositories:
            raise NotFound(repositoryName)
        return {"imageDetails": [{"imageDigest": d, "imageTags": t, "imagePushedAt": T0 + timedelta(minutes=m)}
                                 for d, t, m in self.repositories[repositoryName]]}


def digest(char):
    return "sha256:" + char * 64


def test_2_a_change_to_one_service_rebuilds_only_its_image():
    result = ci_images.classify(["services/parser/handler.py", "README.md"], NAMES)
    assert result == {"images": ["parser"], "web": False, "tex": False}


def test_2_a_change_to_libs_rebuilds_every_image():
    assert ci_images.classify(["libs/froop_keys/keys.py"], NAMES)["images"] == NAMES
    assert ci_images.classify(["libs/froop_runtime/Dockerfile"], NAMES)["images"] == NAMES
    assert ci_images.classify(["scripts/build_images.py"], NAMES)["images"] == NAMES
    assert ci_images.classify([".github/workflows/ci.yml"], NAMES)["images"] == NAMES


def test_2_planning_and_terraform_changes_rebuild_nothing():
    result = ci_images.classify(["planning/AGENTS.md", "infra/envs/dev/main.tf"], NAMES)
    assert result["images"] == [] and not result["web"] and not result["tex"]


def test_2_the_dashboard_rebuilds_when_it_or_the_api_changes():
    assert ci_images.classify(["web/src/App.tsx"], NAMES)["web"]
    assert ci_images.classify(["services/api/froop_api/me.py"], NAMES)["web"]  # the generated types (WEB-014)
    assert not ci_images.classify(["services/scraper/handler.py"], NAMES)["web"]


def test_the_tex_tests_run_when_the_renderer_or_its_libs_change():
    assert ci_images.classify(["services/renderer/fit.py"], NAMES)["tex"]
    assert ci_images.classify(["libs/experience_bank/bank.py"], NAMES)["tex"]
    assert not ci_images.classify(["services/notifier/handler.py"], NAMES)["tex"]


def test_2_changed_images_are_built_and_unchanged_ones_with_an_image_are_not():
    ecr = FakeEcr({f"froop-{n}": [(digest("1"), ["old"], 0)] for n in NAMES})
    assert ci_images.images_to_build(ecr, NAMES, ["api"], SHA) == ["api"]


def test_2_an_image_with_nothing_pushed_yet_is_built_even_if_unchanged():
    ecr = FakeEcr({"froop-api": [(digest("1"), ["old"], 0)]})  # the other repositories don't have images
    assert ci_images.images_to_build(ecr, NAMES, [], SHA) == ["notifier", "parser", "renderer", "scraper"]


def test_2_an_image_already_pushed_for_this_commit_is_not_pushed_again():
    # The ECR repositories are immutable (infra/bootstrap), so a rerun must not push the SHA tag twice.
    ecr = FakeEcr({f"froop-{n}": [(digest("2"), [SHA], 5)] for n in NAMES})
    assert ci_images.images_to_build(ecr, NAMES, NAMES, SHA) == []


def test_2_terraform_gets_the_image_for_this_commit_else_the_newest_one():
    ecr = FakeEcr({
        "froop-api": [(digest("1"), ["x"], 0), (digest("2"), [SHA], 9), (digest("3"), ["later"], 20)],
        "froop-parser": [(digest("4"), ["a"], 0), (digest("5"), ["b"], 7)],
    })
    lines = ci_images.image_variables(ecr, "1.dkr.ecr.us-east-1.amazonaws.com/", SHA)
    assert lines == [f"TF_VAR_api_image_uri=1.dkr.ecr.us-east-1.amazonaws.com/froop-api@{digest('2')}",
                     f"TF_VAR_parser_image_uri=1.dkr.ecr.us-east-1.amazonaws.com/froop-parser@{digest('5')}"]


def test_2_images_are_pinned_by_digest_never_by_tag():
    ecr = FakeEcr({"froop-scraper": [(digest("9"), [SHA], 0)]})
    (line,) = ci_images.image_variables(ecr, "r", SHA)
    assert "@sha256:" in line and SHA not in line


def test_2_every_terraform_image_variable_exists_in_the_dev_environment():
    variables = (ci_images.ROOT / "infra/envs/dev/variables.tf").read_text(encoding="utf-8")
    for name in ci_images.TERRAFORM_VARIABLES.values():
        assert f'variable "{name}"' in variables


def test_2_a_first_push_or_an_unknown_base_builds_everything():
    assert ci_images.changed_files(ci_images.ZERO_SHA, "HEAD") is None
    assert ci_images.changed_files("", "HEAD") is None
