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


class ImageNotFound(Exception):
    pass


class FakeEcr:
    """Just the part of the ECR client that ci_images uses: describe_images, by tag or paginated."""

    class exceptions:
        RepositoryNotFoundException = NotFound
        ImageNotFoundException = ImageNotFound

    def __init__(self, repositories, page_size=2):
        self.repositories = repositories  # {"froop-api": [(digest, tags, minutes)]}
        self.page_size = page_size
        self.calls = []

    def _details(self, repositoryName):
        if repositoryName not in self.repositories:
            raise NotFound(repositoryName)
        return [{"imageDigest": d, "imageTags": t, "imagePushedAt": T0 + timedelta(minutes=m)}
                for d, t, m in self.repositories[repositoryName]]

    def describe_images(self, repositoryName, imageIds=None):
        self.calls.append(imageIds)
        details = self._details(repositoryName)
        if imageIds is None:  # one page only, as the real call without a paginator
            return {"imageDetails": details[:self.page_size]}
        found = [d for d in details if imageIds[0]["imageTag"] in d["imageTags"]]
        if not found:
            raise ImageNotFound(imageIds[0]["imageTag"])
        return {"imageDetails": found}

    def get_paginator(self, operation):
        assert operation == "describe_images"
        fake = self

        class Paginator:
            def paginate(self, repositoryName):
                details = fake._details(repositoryName)
                for i in range(0, max(len(details), 1), fake.page_size):
                    yield {"imageDetails": details[i:i + fake.page_size]}
        return Paginator()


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
    assert ci_images.classify([".github/workflows/ci.yml"], NAMES)["web"]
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


REGISTRY = "1.dkr.ecr.us-east-1.amazonaws.com/"
OLDER = "b" * 40
OLDEST = "c" * 40


def test_2_terraform_gets_the_image_for_this_commit_else_the_one_from_the_nearest_ancestor():
    ecr = FakeEcr({
        "froop-api": [(digest("1"), ["x"], 0), (digest("2"), [SHA], 9), (digest("3"), ["later"], 20)],
        "froop-parser": [(digest("4"), [OLDEST], 0), (digest("5"), [OLDER], 7), (digest("6"), ["unrelated"], 30)],
    })
    lines = ci_images.image_variables(ecr, REGISTRY, SHA, ancestors=[OLDER, OLDEST])
    assert lines == [f"TF_VAR_api_image_uri={REGISTRY}froop-api@{digest('2')}",
                     f"TF_VAR_parser_image_uri={REGISTRY}froop-parser@{digest('5')}"]


def test_2_the_requested_tag_is_found_when_it_is_beyond_the_first_page_of_images():
    images = [(digest(str(i)), [f"t{i}"], i) for i in range(1, 8)] + [(digest("a"), [SHA], 0)]
    ecr = FakeEcr({"froop-api": images}, page_size=3)  # the SHA's image is the oldest, on the last page
    assert ci_images.tagged_digest(ecr, "api", SHA) == digest("a")
    assert ecr.calls == [[{"imageTag": SHA}]]  # asked for that tag, not for a listing
    assert ci_images.images_to_build(ecr, ["api"], ["api"], SHA) == []


def test_2_a_missing_tag_or_repository_is_none_not_an_error():
    ecr = FakeEcr({"froop-api": [(digest("1"), ["x"], 0)]})
    assert ci_images.tagged_digest(ecr, "api", SHA) is None
    assert ci_images.tagged_digest(ecr, "scraper", SHA) is None
    assert ci_images.image_state(ecr, "api", SHA, [OLDER]) == (None, None)


def test_2_an_unchanged_function_keeps_its_images_digest_when_newer_images_were_pushed_after_it():
    # api was last built at OLDER; later pushes of other tags (a newer commit's rebuild) must not be picked up.
    ecr = FakeEcr({"froop-api": [(digest("1"), [OLDER], 0)] + [(digest(str(i)), [f"later{i}"], 10 + i) for i in range(2, 9)]},
                  page_size=2)
    assert ci_images.image_state(ecr, "api", SHA, [OLDER]) == (None, digest("1"))


def test_2_a_rerun_of_an_older_commit_pins_that_commits_images_not_the_newest():
    ecr = FakeEcr({"froop-api": [(digest("1"), [OLDEST], 0), (digest("2"), [OLDER], 10), (digest("3"), [SHA], 20)]})
    # Rerunning OLDER (SHA is a descendant that has since built a newer api image).
    assert ci_images.image_variables(ecr, REGISTRY, OLDER, names=["api"], ancestors=[OLDEST]) == [
        f"TF_VAR_api_image_uri={REGISTRY}froop-api@{digest('2')}"]
    # Rerunning a commit that didn't change api: the nearest ancestor's image, even with newer ones pushed.
    unchanged = "d" * 40
    assert ci_images.image_variables(ecr, REGISTRY, unchanged, names=["api"], ancestors=[OLDER, OLDEST]) == [
        f"TF_VAR_api_image_uri={REGISTRY}froop-api@{digest('2')}"]


def test_2_the_repository_pagination_finds_an_image_on_a_later_page_and_an_empty_repository():
    assert ci_images.has_any_image(FakeEcr({"froop-api": [(digest("1"), ["x"], 0)]}), "api")
    assert not ci_images.has_any_image(FakeEcr({"froop-api": []}), "api")
    assert not ci_images.has_any_image(FakeEcr({}), "api")


def test_2_the_ecr_call_shape_matches_the_real_client():
    import boto3
    from botocore.stub import Stubber
    ecr = boto3.client("ecr", region_name="us-east-1", aws_access_key_id="x", aws_secret_access_key="x")
    with Stubber(ecr) as stub:
        pushed = T0
        stub.add_response("describe_images", {"imageDetails": [{"imageDigest": digest("7"), "imageTags": [SHA],
                                                                 "imagePushedAt": pushed}]},
                          {"repositoryName": "froop-api", "imageIds": [{"imageTag": SHA}]})
        stub.add_client_error("describe_images", "ImageNotFoundException",
                              expected_params={"repositoryName": "froop-api", "imageIds": [{"imageTag": OLDER}]})
        stub.add_client_error("describe_images", "RepositoryNotFoundException",
                              expected_params={"repositoryName": "froop-api", "imageIds": [{"imageTag": OLDER}]})
        assert ci_images.tagged_digest(ecr, "api", SHA) == digest("7")
        assert ci_images.tagged_digest(ecr, "api", OLDER) is None
        assert ci_images.tagged_digest(ecr, "api", OLDER) is None
        stub.assert_no_pending_responses()


def test_2_ancestor_shas_are_the_commits_before_the_given_one(tmp_path):
    import subprocess
    git = lambda *a: subprocess.run(["git", *a], cwd=tmp_path, check=True, capture_output=True, text=True).stdout.strip()  # noqa: E731
    git("init", "-q"); git("config", "user.email", "t@example.com"); git("config", "user.name", "t")
    shas = []
    for i in range(3):
        (tmp_path / "f").write_text(str(i))
        git("add", "f"); git("commit", "-qm", str(i)); shas.append(git("rev-parse", "HEAD"))
    old_root = ci_images.ROOT
    ci_images.ROOT = tmp_path
    try:
        assert ci_images.ancestor_shas(shas[2]) == [shas[1], shas[0]]
        assert ci_images.ancestor_shas(shas[0]) == []
    finally:
        ci_images.ROOT = old_root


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


def _cli_repo(tmp_path, monkeypatch, ecr, commits=3):
    """A temp git repo as ci_images.ROOT, and a fake ECR/STS behind main(); returns the commit SHAs, oldest first."""
    import subprocess
    git = lambda *a: subprocess.run(["git", *a], cwd=tmp_path, check=True, capture_output=True, text=True).stdout.strip()  # noqa: E731
    git("init", "-q"); git("config", "user.email", "t@example.com"); git("config", "user.name", "t")
    shas = []
    for i in range(commits):
        (tmp_path / "f").write_text(str(i))
        git("add", "f"); git("commit", "-qm", str(i)); shas.append(git("rev-parse", "HEAD"))
    (tmp_path / "services").mkdir()
    for name in NAMES:
        (tmp_path / "services" / name).mkdir()
        (tmp_path / "services" / name / "Dockerfile").write_text("FROM x")
    ecr.meta = type("Meta", (), {"region_name": "us-east-1"})()
    monkeypatch.setattr(ci_images, "ROOT", tmp_path)
    monkeypatch.setattr(ci_images, "_ecr", lambda: ecr)
    monkeypatch.setattr(ci_images, "_account", lambda: "1")
    return shas


def test_2_the_digests_command_pins_an_unchanged_image_on_a_docs_only_push(tmp_path, monkeypatch, capsys):
    ecr = FakeEcr({"froop-api": [(digest("1"), ["placeholder"], 0)]})
    shas = _cli_repo(tmp_path, monkeypatch, ecr)
    ecr.repositories["froop-api"] = [(digest("1"), [shas[0]], 0)]  # built at the oldest commit; HEAD is docs-only
    assert ci_images.main(["digests", shas[2]]) == 0
    assert capsys.readouterr().out.split() == [f"TF_VAR_api_image_uri=1.dkr.ecr.us-east-1.amazonaws.com/froop-api@{digest('1')}"]


def test_2_the_digests_command_fails_naming_a_function_whose_image_is_older_than_the_lookback(tmp_path, monkeypatch, capsys):
    ecr = FakeEcr({"froop-api": [(digest("1"), ["d" * 40], 0)], "froop-parser": [(digest("2"), ["x"], 0)]})
    shas = _cli_repo(tmp_path, monkeypatch, ecr)
    ecr.repositories["froop-parser"] = [(digest("2"), [shas[1]], 0)]
    assert ci_images.main(["digests", shas[2]]) == 1
    captured = capsys.readouterr()
    assert "api" in captured.err and "parser" not in captured.err and "lookback" in captured.err
    assert captured.out == ""


def test_2_a_repository_with_no_images_is_left_unset_not_an_error():
    assert ci_images.image_variables(FakeEcr({}), REGISTRY, SHA, ancestors=[OLDER]) == []
