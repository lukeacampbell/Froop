"""Build the Lambda images, tagged with the commit SHA (OPS-T05).

    python scripts/build_images.py                      # build every image here, tag = HEAD's SHA
    python scripts/build_images.py --only api scraper   # some images (the base is always built first)
    python scripts/build_images.py --registry 123.dkr.ecr.us-east-1.amazonaws.com --push
    python scripts/build_images.py --dry-run            # print the commands only

The shared base image (libs/froop_runtime, OPS-004) is built first and passed to each function's
Dockerfile as BASE_IMAGE. It's never pushed: every function image already contains it. A function
image is `froop-<name>:<sha>`, the name of its ECR repository (infra/bootstrap), so the
repository's URL plus this tag is what Terraform's `*_image_uri` variables take. The images
are built for linux/amd64, the Lambda architecture Terraform sets.
"""
import argparse
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BASE_DOCKERFILE = "libs/froop_runtime/Dockerfile"
BASE_NAME = "froop-base"
PLATFORM = "linux/amd64"
SHA_PATTERN = re.compile(r"^[0-9a-f]{40}$")


def validate_sha(sha):
    """Images are tagged with the full commit SHA, so a tag names exactly one commit."""
    if not SHA_PATTERN.match(sha or ""):
        raise ValueError(f"expected a full 40-character lowercase commit SHA, got {sha!r}")
    return sha


def image_names(root=ROOT):
    """Every service that has a Dockerfile (matcher is added with JDM-T10; no dispatcher exists per OPS-I05)."""
    return sorted(d.name for d in (Path(root) / "services").iterdir() if (d / "Dockerfile").is_file())


def image_ref(name, sha, registry=None):
    ref = f"froop-{name}:{sha}"
    return f"{registry.rstrip('/')}/{ref}" if registry else ref


LAMBDA_FLAGS = ("--platform", PLATFORM, "--provenance=false", "--sbom=false")


def build_plan(sha, names, registry=None, push=False):
    """The docker commands, in order: the base image, then each function image, then pushes."""
    validate_sha(sha)
    base = f"{BASE_NAME}:{sha}"
    # Lambda accepts only a single-platform Docker v2 or OCI image manifest. BuildKit's default
    # provenance and SBOM attestations turn the push into an image index, which Lambda rejects
    # ("image manifest, config or layer media type ... is not supported").
    commands = [["docker", "build", *LAMBDA_FLAGS, "-f", BASE_DOCKERFILE, "-t", base, "."]]
    for name in names:
        commands.append(["docker", "build", *LAMBDA_FLAGS, "--build-arg", f"BASE_IMAGE={base}",
                         "-f", f"services/{name}/Dockerfile", "-t", image_ref(name, sha, registry), "."])
    if push:
        if not registry:
            raise ValueError("--push needs --registry")
        commands += [["docker", "push", image_ref(name, sha, registry)] for name in names]
    return commands


def head_sha():
    return subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip()


def main(argv):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--sha", help="the commit to tag with (default: HEAD)")
    parser.add_argument("--only", nargs="+", metavar="NAME", help="build only these images")
    parser.add_argument("--registry", help="the ECR registry host, prefixed to each tag")
    parser.add_argument("--push", action="store_true", help="push each image (needs --registry)")
    parser.add_argument("--dry-run", action="store_true", help="print the commands, run none")
    args = parser.parse_args(argv)
    available = image_names()
    names = args.only or available
    unknown = [n for n in names if n not in available]
    if unknown:
        parser.error(f"no Dockerfile for: {', '.join(unknown)} (have: {', '.join(available)})")
    try:
        commands = build_plan(args.sha or head_sha(), names, args.registry, args.push)
    except ValueError as err:
        parser.error(str(err))
    for command in commands:
        print("+ " + " ".join(command), flush=True)
        if not args.dry_run and subprocess.run(command, cwd=ROOT).returncode != 0:
            print(f"Failed: {' '.join(command)}", file=sys.stderr)
            return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
