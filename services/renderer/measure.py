"""DEL-T01 criterion 5: compile the clean EB-T08 sample inside the Lambda runtime and time it.

A measurement harness only, not the Renderer handler (DEL-T04). It compiles with
the hardened settings DEL-002 requires, in a temporary directory under /tmp,
and reports the time, the page count, and whether the PDF exists.
"""
import os
import re
import subprocess
import tempfile
import time

from experience_bank import sample_files

_STARTED = time.monotonic()  # module import time, for the cold start


def compile_tex(tex, timeout=20):
    """pdflatex with no shell escape and paranoid file access, in a fresh /tmp directory."""
    env = dict(os.environ, openin_any="p", openout_any="p")
    with tempfile.TemporaryDirectory(dir="/tmp") as work:
        path = os.path.join(work, "resume.tex")
        with open(path, "w", encoding="utf-8") as handle:
            handle.write(tex)
        started = time.monotonic()
        result = subprocess.run(
            ["pdflatex", "-no-shell-escape", "-interaction=nonstopmode", "-halt-on-error", "resume.tex"],
            cwd=work, env=env, capture_output=True, text=True, timeout=timeout)
        seconds = time.monotonic() - started
        pdf = os.path.join(work, "resume.pdf")
        written = re.search(r"Output written on resume\.pdf \((\d+) pages?", result.stdout)
        pages = int(written.group(1)) if written and os.path.exists(pdf) else None
        return {"ok": result.returncode == 0 and pages is not None, "seconds": round(seconds, 2), "pages": pages,
                "log": result.stdout[-1500:] if result.returncode else ""}


def handler(event, context):
    sample = event.get("sample", "clean")
    tex = event.get("tex") or sample_files.read(sample).decode("utf-8")
    first = compile_tex(tex)
    second = compile_tex(tex)
    return {"sample": sample, "first": first, "second": second,
            "sinceImport": round(time.monotonic() - _STARTED, 2)}
