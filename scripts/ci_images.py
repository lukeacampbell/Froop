"""Which images a change needs, and which ECR image each Terraform variable gets (OPS-T06).

    python scripts/ci_images.py changes BASE HEAD       # print `images=`, `web=`, `tex=` lines for $GITHUB_OUTPUT
    python scripts/ci_images.py needed SHA --changed "api scraper"   # images to build and push now
    python scripts/ci_images.py digests SHA             # print TF_VAR_<name>_image_uri=<repo>@sha256:... lines

`changes` and `needed` follow OPS-004: a change under libs/ (the shared base image), to the build script, or to ci.yml rebuilds every
image, and a change under services/<name>/ rebuilds that image. `digests` pins every image Terraform
deploys by digest: the one tagged with the commit SHA if it was pushed, else the one built at the nearest
earlier commit on main (within ANCESTOR_LIMIT commits; a function whose repository has images but none in that
range makes `digests` exit 1 naming it, rather than be left out of the plan) (an unchanged function keeps the image its source is at, however many images were
pushed since, so a delayed rerun picks the same images the original run did), so a deploy always passes
every image the environment already runs (scripts/check_plan.py stops a plan
that would delete a module whose image was left out). Images that don't exist yet are left unset, and
Terraform leaves the module that needs them out (OPS-T03).
"""
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
ZERO_SHA = "0" * 40
ANCESTOR_LIMIT = 200  # how far back an unchanged image is looked for
# ECR repository (froop-<name>, infra/bootstrap) -> the infra/envs/dev variable that takes its image.
TERRAFORM_VARIABLES = {name: f"{name}_image_uri" for name in ("api", "scraper", "matcher", "parser", "renderer", "notifier")}
# libs/ is the shared base image (OPS-004); the build script and the CI job that checks the images change how every image is built.
SHARED_IMAGE_INPUTS = ("libs/", "scripts/build_images.py", ".github/workflows/ci.yml")
TEX_INPUTS = ("services/renderer/", "libs/", ".github/workflows/ci.yml")


def image_names(root=ROOT):
    return sorted(d.name for d in (Path(root) / "services").iterdir() if (d / "Dockerfile").is_file())


def classify(changed_files, names):
    """What a set of changed files affects: images to rebuild, the dashboard, and the TeX tests."""
    files = [f.replace("\\", "/") for f in changed_files]
    shared = any(f.startswith(SHARED_IMAGE_INPUTS) for f in files)
    images = [n for n in names if shared or any(f.startswith(f"services/{n}/") for f in files)]
    return {
        "images": images,
        "web": any(f.startswith(("web/", "services/api/")) or f == ".github/workflows/ci.yml" for f in files),
        "tex": any(f.startswith(TEX_INPUTS) for f in files),
    }


def tagged_digest(ecr, name, tag):
    """The digest of froop-<name>'s image tagged `tag`, or None when the repository or the tag doesn't exist.

    Asks for the exact tag, so it never depends on how many images the repository holds (describe_images
    without imageIds returns one page).
    """
    try:
        details = ecr.describe_images(repositoryName=f"froop-{name}", imageIds=[{"imageTag": tag}])["imageDetails"]
    except (ecr.exceptions.RepositoryNotFoundException, ecr.exceptions.ImageNotFoundException):
        return None
    return details[0]["imageDigest"] if details else None


def image_state(ecr, name, sha, ancestors=()):
    """(digest of the image tagged `sha` or None, digest of the nearest ancestor's image or None).

    Every image is tagged with the commit that built it, and an image is built only when its inputs
    changed, so the image an unchanged function should keep is the one built at the nearest ancestor of
    `sha` that has one. That is a property of the commit, not of the registry's contents: a rerun of an
    older commit gets that commit's images however much has been pushed since.
    """
    tagged = tagged_digest(ecr, name, sha)
    if tagged is not None:
        return tagged, tagged
    for ancestor in ancestors:
        digest = tagged_digest(ecr, name, ancestor)
        if digest is not None:
            return None, digest
    return None, None


def ancestor_shas(sha, limit=ANCESTOR_LIMIT):
    """The commits before `sha` on its first-parent line (main's history), nearest first."""
    out = subprocess.run(["git", "rev-list", "--first-parent", f"--max-count={limit + 1}", sha], cwd=ROOT,
                         text=True, capture_output=True, check=True).stdout.split()
    return out[1:]


def images_to_build(ecr, names, changed, sha):
    """Changed images, plus any with nothing pushed yet, minus any already pushed for this commit."""
    build = []
    for name in names:
        tagged = tagged_digest(ecr, name, sha)
        if tagged is None and (name in changed or not has_any_image(ecr, name)):
            build.append(name)
    return build


def has_any_image(ecr, name):
    """Whether froop-<name> holds any image. The listing is paginated, and one image is enough to know."""
    try:
        for page in ecr.get_paginator("describe_images").paginate(repositoryName=f"froop-{name}"):
            if page["imageDetails"]:
                return True
    except ecr.exceptions.RepositoryNotFoundException:
        pass
    return False


class ImageNotFoundForCommit(Exception):
    """A function's repository holds images, but none belongs to this commit or its lookback ancestors."""


def image_variables(ecr, registry, sha, names=tuple(TERRAFORM_VARIABLES), ancestors=()):
    """TF_VAR lines for every image Terraform deploys.

    A repository with no image at all is left unset (nothing deployed yet; Terraform leaves the module out).
    A repository that has images, but none at `sha` or within `ancestors`, raises: that function is deployed
    from an image older than the lookback (or one ECR's lifecycle expired), and leaving it out would make the
    plan delete the function. Falling back to the newest image would be wrong: it may be built from code that
    is not an ancestor of this commit (a rerun of an older commit, or an unmerged branch).
    """
    lines, stale = [], []
    for name in names:
        _, digest = image_state(ecr, name, sha, ancestors)
        if digest:
            lines.append(f"TF_VAR_{TERRAFORM_VARIABLES[name]}={registry.rstrip('/')}/froop-{name}@{digest}")
        elif has_any_image(ecr, name):
            stale.append(name)
    if stale:
        raise ImageNotFoundForCommit(
            f"no image tagged with {sha} or any of its {len(ancestors)} nearest ancestors for: {', '.join(stale)}. "
            "The function's image is older than the lookback (ANCESTOR_LIMIT); rebuild it by running deploy.yml "
            "after a change under its folder, or raise ANCESTOR_LIMIT.")
    return lines


def changed_files(base, head):
    if not base or base == ZERO_SHA:
        return None
    out = subprocess.run(["git", "diff", "--name-only", f"{base}...{head}"], cwd=ROOT, text=True,
                         capture_output=True, check=True).stdout
    return [line for line in out.splitlines() if line]


def _ecr():
    import boto3  # CI sets AWS_REGION (the froop-dev environment's variable); never named here
    return boto3.client("ecr")


def _account():
    import boto3
    return boto3.client("sts").get_caller_identity()["Account"]


def main(argv):
    names = image_names()
    if argv[:1] == ["changes"] and len(argv) == 3:
        files = changed_files(argv[1], argv[2])
        result = {"images": names, "web": True, "tex": True} if files is None else classify(files, names)
        print(f"images={' '.join(result['images'])}")
        print(f"web={str(result['web']).lower()}")
        print(f"tex={str(result['tex']).lower()}")
        return 0
    if argv[:1] == ["needed"] and len(argv) >= 2:
        changed = argv[argv.index("--changed") + 1].split() if "--changed" in argv else []
        print(" ".join(images_to_build(_ecr(), names, changed, argv[1])))
        return 0
    if argv[:1] == ["digests"] and len(argv) == 2:
        ecr = _ecr()
        registry = f"{_account()}.dkr.ecr.{ecr.meta.region_name}.amazonaws.com"
        try:
            lines = image_variables(ecr, registry, argv[1], ancestors=ancestor_shas(argv[1]))
        except ImageNotFoundForCommit as error:
            print(f"error: {error}", file=sys.stderr)
            return 1
        print("\n".join(lines))
        return 0
    print(__doc__)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
