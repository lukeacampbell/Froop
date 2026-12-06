"""Which images a change needs, and which ECR image each Terraform variable gets (OPS-T06).

    python scripts/ci_images.py changes BASE HEAD       # print `images=`, `web=`, `tex=` lines for $GITHUB_OUTPUT
    python scripts/ci_images.py needed SHA --changed "api scraper"   # images to build and push now
    python scripts/ci_images.py digests SHA             # print TF_VAR_<name>_image_uri=<repo>@sha256:... lines

`changes` and `needed` follow OPS-004: a change under libs/ (the shared base image), to the build script, or to ci.yml rebuilds every
image, and a change under services/<name>/ rebuilds that image. `digests` pins every image Terraform
deploys by digest: the one tagged with the commit SHA if it was pushed, else the newest in the repository,
so a deploy always passes every image the environment already runs (scripts/check_plan.py stops a plan
that would delete a module whose image was left out). Images that don't exist yet are left unset, and
Terraform leaves the module that needs them out (OPS-T03).
"""
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
ZERO_SHA = "0" * 40
# ECR repository (froop-<name>, infra/bootstrap) -> the infra/envs/dev variable that takes its image.
TERRAFORM_VARIABLES = {name: f"{name}_image_uri" for name in ("api", "scraper", "parser", "renderer", "notifier")}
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
        "web": any(f.startswith("web/") or f.startswith("services/api/") for f in files),
        "tex": any(f.startswith(TEX_INPUTS) for f in files),
    }


def image_state(ecr, name, sha):
    """(digest of the image tagged with `sha` or None, digest of the newest image or None)."""
    repository = f"froop-{name}"
    try:
        details = ecr.describe_images(repositoryName=repository)["imageDetails"]
    except ecr.exceptions.RepositoryNotFoundException:
        return None, None
    tagged = next((d["imageDigest"] for d in details if sha in d.get("imageTags", [])), None)
    newest = max(details, key=lambda d: d["imagePushedAt"], default=None)
    return tagged, newest["imageDigest"] if newest else None


def images_to_build(ecr, names, changed, sha):
    """Changed images, plus any with nothing pushed yet, minus any already pushed for this commit."""
    build = []
    for name in names:
        tagged, newest = image_state(ecr, name, sha)
        if tagged is None and (name in changed or newest is None):
            build.append(name)
    return build


def image_variables(ecr, registry, sha, names=tuple(TERRAFORM_VARIABLES)):
    lines = []
    for name in names:
        tagged, newest = image_state(ecr, name, sha)
        digest = tagged or newest
        if digest:
            lines.append(f"TF_VAR_{TERRAFORM_VARIABLES[name]}={registry.rstrip('/')}/froop-{name}@{digest}")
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
        import boto3
        registry = f"{boto3.client('sts').get_caller_identity()['Account']}.dkr.ecr.{_ecr().meta.region_name}.amazonaws.com"
        print("\n".join(image_variables(_ecr(), registry, argv[1])))
        return 0
    print(__doc__)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
