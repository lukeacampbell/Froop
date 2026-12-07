"""OPS-T05: the images' structure and tagging, checked from the Dockerfiles with no Docker."""
import re
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import build_images  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
SHA = "0123456789abcdef0123456789abcdef01234567"
# Where Terraform sets each image's environment variables (OPS-I01).
TERRAFORM = {"api": "infra/modules/app/api.tf", "scraper": "infra/modules/ingestion/main.tf",
             "matcher": "infra/modules/ingestion/matcher.tf",
             "parser": "infra/modules/resumes/parser.tf", "renderer": "infra/modules/resumes/delivery.tf",
             "notifier": "infra/modules/resumes/delivery.tf"}


def dockerfile(name):
    return (ROOT / "services" / name / "Dockerfile").read_text()


def instructions(text):
    """Dockerfile lines with comments dropped and continuations joined."""
    joined = re.sub(r"\\\n", " ", text)
    return [ln.strip() for ln in joined.splitlines() if ln.strip() and not ln.strip().startswith("#")]


NAMES = build_images.image_names()


def test_every_function_that_has_an_image_is_known():
    assert {"api", "notifier", "parser", "renderer", "scraper"} <= set(NAMES)


def test_1_the_base_image_is_python_plus_libs_and_is_built_first():
    base = instructions((ROOT / build_images.BASE_DOCKERFILE).read_text())
    assert base[0].startswith("FROM public.ecr.aws/lambda/python:3.12")
    for lib in ("froop_keys", "froop_budget", "froop_logging", "experience_bank", "froop_runtime"):
        assert any(f"{lib}" in line and line.startswith("COPY") for line in base), lib
    plan = build_images.build_plan(SHA, NAMES)
    assert plan[0][plan[0].index("-f") + 1] == build_images.BASE_DOCKERFILE
    assert all("--build-arg" not in c for c in plan[:1])


@pytest.mark.parametrize("name", NAMES)
def test_1_each_function_image_starts_from_the_base_and_adds_only_its_own_code(name):
    lines = instructions(dockerfile(name))
    assert any(re.match(r"ARG BASE_IMAGE=", ln) for ln in lines)
    froms = [ln for ln in lines if ln.startswith("FROM ")]
    assert froms[-1] == "FROM ${BASE_IMAGE}"
    copies = [ln for ln in lines if ln.startswith("COPY ") and "--from" not in ln]
    assert not [c for c in copies if "libs/" in c], "libs/ comes from the base image"
    assert all(f"services/{name}/" in c for c in copies)
    plan = build_images.build_plan(SHA, [name])
    assert f"BASE_IMAGE=froop-base:{SHA}" in plan[1]


@pytest.mark.parametrize("name", NAMES)
def test_2_no_image_has_a_browser(name):
    text = dockerfile(name).lower()
    for browser in ("chromium", "playwright", "selenium", "chrome"):
        assert browser not in text
    req = ROOT / "services" / name / "requirements.txt"
    if req.exists():
        assert not re.search(r"playwright|selenium|pyppeteer", req.read_text().lower())


def test_2_only_the_renderer_image_has_tex():
    for name in NAMES:
        has_tex = re.search(r"texlive|tlmgr|pdflatex|install-tl", dockerfile(name), re.I) is not None
        assert has_tex == (name == "renderer"), name
    base = (ROOT / build_images.BASE_DOCKERFILE).read_text()
    assert not re.search(r"texlive|tlmgr|pdflatex", base, re.I)


@pytest.mark.parametrize("name", NAMES)
def test_3_each_image_declares_its_handler_entry_point(name):
    cmd = [ln for ln in instructions(dockerfile(name)) if ln.startswith("CMD ")]
    assert len(cmd) == 1
    module, function = re.search(r'\["([\w.]+)"\]', cmd[0]).group(1).rsplit(".", 1)
    source = (ROOT / "services" / name / f"{module}.py").read_text()
    assert re.search(rf"^(def {function}\b|{function}\s*=)", source, re.M), f"{module}.{function} not found"


@pytest.mark.parametrize("name", NAMES)
def test_3_each_image_declares_the_variables_it_cannot_run_without_and_terraform_sets_them(name):
    env = [ln for ln in instructions(dockerfile(name)) if ln.startswith("ENV FROOP_REQUIRED_ENV=")]
    assert len(env) == 1
    names = re.search(r'="([^"]+)"', env[0]).group(1).split(",")
    assert names and "TABLE_NAME" in names
    terraform = (ROOT / TERRAFORM[name]).read_text()
    for var in names:
        assert re.search(rf"^\s*{var}\s*=", terraform, re.M), f"{var} is not set for {name} in {TERRAFORM[name]}"


def test_3_the_base_image_runs_the_start_up_check_before_the_lambda_runtime():
    base = instructions((ROOT / build_images.BASE_DOCKERFILE).read_text())
    assert 'ENTRYPOINT ["/froop-entrypoint.sh"]' in base
    for name in NAMES:
        assert not [ln for ln in instructions(dockerfile(name)) if ln.startswith("ENTRYPOINT")], name


def test_4_images_are_tagged_with_the_full_commit_sha():
    plan = build_images.build_plan(SHA, ["api", "renderer"], registry="1.dkr.ecr.us-east-1.amazonaws.com", push=True)
    tags = [c[c.index("-t") + 1] for c in plan if "-t" in c]
    assert tags == [f"froop-base:{SHA}", f"1.dkr.ecr.us-east-1.amazonaws.com/froop-api:{SHA}",
                    f"1.dkr.ecr.us-east-1.amazonaws.com/froop-renderer:{SHA}"]
    assert [c[:2] for c in plan[-2:]] == [["docker", "push"]] * 2
    assert all(c[-1] != "froop-base" and "froop-base" not in c[-1] for c in plan if c[1] == "push")


@pytest.mark.parametrize("bad", ["", "main", "latest", "abc1234", SHA.upper(), SHA + "0"])
def test_4_a_tag_that_is_not_a_full_sha_is_refused(bad):
    with pytest.raises(ValueError):
        build_images.build_plan(bad, ["api"])


def test_4_pushing_needs_a_registry():
    with pytest.raises(ValueError):
        build_images.build_plan(SHA, ["api"], push=True)


def test_4_image_names_match_the_ecr_repositories_bootstrap_creates():
    bootstrap = (ROOT / "infra/bootstrap/main.tf").read_text()
    assert 'name                 = "froop-${each.value}"' in bootstrap
    variables = (ROOT / "infra/bootstrap/variables.tf").read_text()
    for name in NAMES:
        assert f'"{name}"' in variables


def test_1_a_workflow_that_builds_a_function_image_by_hand_builds_the_base_first():
    for path in (ROOT / ".github" / "workflows").glob("*.yml"):
        lines = path.read_text(encoding="utf-8").splitlines()
        for number, line in enumerate(lines):
            if "docker build" in line and "-f services/" in line:
                earlier = "\n".join(lines[:number])
                assert "-f libs/froop_runtime/Dockerfile" in earlier, f"{path.name}:{number + 1}"


def test_4_images_are_single_manifest_for_lambda():
    """Lambda rejects image indexes, so every build turns off provenance and SBOM attestations."""
    for command in build_images.build_plan("a" * 40, ["api", "scraper"], registry="r.example", push=True):
        if command[:2] == ["docker", "build"]:
            assert "--provenance=false" in command and "--sbom=false" in command
