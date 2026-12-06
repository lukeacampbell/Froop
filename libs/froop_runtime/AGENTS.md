# libs/froop_runtime

The shared base image (`Dockerfile`) and the start-up check every Lambda image runs (`__init__.py`, `entrypoint.sh`).

- **Area:** build-and-operation (shared: Ryan Fusco coordinates; Graham Cohick and Luke Campbell co-own)
- **Owner:** all three owners
- **Tasks:** OPS-T05
- **Provides:** the base image `froop-base` (Python 3.12 Lambda runtime, `boto3`, and `libs/`), and the `FROOP_REQUIRED_ENV` convention (OPS-I01): an image lists the environment variables it can't run without, and the function fails at start-up with a clear message when one is missing.
- **Consumes:** every `services/<name>/Dockerfile` builds `FROM` the base image.
- **Read first:** the root `AGENTS.md`, then `planning/architecture/build-and-operation/AGENTS.md`, `implementation-plan.md` (OPS-T05), and `architecture.md` (OPS-004, OPS-I01).
- **Tests:** `python scripts/run_tests.py libs/froop_runtime`. Unit tests use no real AWS, network, or Docker.
- A change to anything under `libs/` rebuilds every image (OPS-004). Build the images with `python scripts/build_images.py`.
