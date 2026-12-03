"""The EB-T08 sample resumes, shared by experience-bank's and delivery's tests.

Each sample is `samples/{name}.tex` with `samples/{name}.expected.json`: what the
deterministic parser (EB-T03, EB-T04) must produce. Every person, employer, phone
number (555-01xx), and address (example.com) in them is made up.
"""
import json
from pathlib import Path

SAMPLES_DIR = Path(__file__).resolve().parent / "samples"
MAX_UPLOAD_BYTES = 1024 * 1024
GENERATED = ("over_1mb",)  # built at test time: files over 1 MB stay out of git (OPS-016)


def names():
    """Every sample name, including the generated ones."""
    return sorted({p.name[: -len(".expected.json")] for p in SAMPLES_DIR.glob("*.expected.json")})


def read(name):
    """A sample's exact bytes."""
    if name == "over_1mb":
        return oversized_upload()
    return (SAMPLES_DIR / f"{name}.tex").read_bytes()


def expected(name):
    return json.loads((SAMPLES_DIR / f"{name}.expected.json").read_text(encoding="utf-8"))


def oversized_upload():
    """The clean resume padded with a comment until it's 1 MB plus one byte."""
    clean = (SAMPLES_DIR / "clean.tex").read_bytes()
    padding = MAX_UPLOAD_BYTES + 1 - len(clean)
    filler = (b"% padding to exceed the upload limit\n" * (padding // 37 + 1))[:padding - 1] + b"\n"
    return filler + clean
