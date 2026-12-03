"""DEL-T02 criteria 2 to 4: compile a resume with pdflatex, hardened (DEL-002, DEL-024).

- The document is checked first (DEL-024): its preamble must be the Froop
  template's, and every command in its body must be on the allowed list. TeX
  Live 2026 ignores `openin_any`, so this check, not TeX, is what stops a
  document from reading files such as /proc/self/environ.
- `-no-shell-escape`: \\write18 can never run a program.
- `openout_any=p` (paranoid): TeX can't write outside the work directory.
  `openin_any=p` is set too, though TeX Live 2026 no longer honors it.
- pdflatex gets a minimal environment, with no AWS credentials in it.
- A fresh temporary directory under /tmp for each compile (only /tmp is
  writable in Lambda), removed afterwards.
- A time limit, `RENDER_COMPILE_TIMEOUT_SECONDS` (default 20).
The page count is read from the PDF that was produced (criterion 4).
"""
import os
import re
import subprocess
import tempfile
from dataclasses import dataclass

from sanitize import ALLOWED, ENVIRONMENTS
from template import PREAMBLE

DEFAULT_TIMEOUT_SECONDS = 20.0
BODY_COMMANDS = ALLOWED | {"section", "textasciicircum"}  # plus what build_document and sanitize write
_ENV_KEEP = ("PATH", "TEXMFVAR", "TEXMFCACHE", "TEXMFCONFIG", "TEXMFHOME", "LANG")
_COMMAND = re.compile(r"\\([A-Za-z]+)")
_ENVIRONMENT = re.compile(r"\\(?:begin|end)\s*\{([^}]*)\}")
_PAGES = re.compile(rb"/Type\s*/Pages\b[^>]*?/Count\s+(\d+)|/Count\s+(\d+)[^>]*?/Type\s*/Pages\b", re.S)


class CompileFailed(Exception):
    """The resume didn't compile. `reason` is latex_error, timeout, or no_pdf; `log` is the end of the TeX log."""

    def __init__(self, reason, log=""):
        self.reason, self.log = reason, log
        super().__init__(reason)


@dataclass(frozen=True)
class CompiledPdf:
    pdf: bytes
    pages: int


def timeout_from_env():
    return float(os.environ.get("RENDER_COMPILE_TIMEOUT_SECONDS", DEFAULT_TIMEOUT_SECONDS))


def hardened_env():
    """A minimal environment for pdflatex: PATH and TeX's settings only, never AWS credentials."""
    env = {k: os.environ[k] for k in _ENV_KEEP if k in os.environ}
    env.update(HOME="/tmp", openin_any="p", openout_any="p", shell_escape="f")
    return env


def check_document(tex):
    """Refuse any document that isn't the Froop template with allowed commands (DEL-024)."""
    if not tex.startswith(PREAMBLE):
        raise CompileFailed("unsafe_document", "The preamble isn't the Froop template's")
    body = tex[len(PREAMBLE):]
    if "^^" in body:
        raise CompileFailed("unsafe_document", "^^ character codes aren't allowed")
    for name in _COMMAND.findall(body):
        if name not in BODY_COMMANDS:
            raise CompileFailed("unsafe_document", f"\\{name} isn't allowed")
    for env in _ENVIRONMENT.findall(body):
        if env not in ENVIRONMENTS | {"document"}:
            raise CompileFailed("unsafe_document", f"The {env} environment isn't allowed")


def compile_pdf(tex, timeout=None, workdir_parent=None, *, unchecked_for_measurement=False):
    """Compile one .tex document. Returns CompiledPdf; raises CompileFailed.

    Every document is checked first. Only the DEL-T01 measurement harness may skip
    the check, to time a raw sample; the Renderer never does.
    """
    if not unchecked_for_measurement:
        check_document(tex)
    timeout = timeout_from_env() if timeout is None else timeout
    parent = workdir_parent or ("/tmp" if os.path.isdir("/tmp") else None)
    with tempfile.TemporaryDirectory(dir=parent) as work:
        with open(os.path.join(work, "resume.tex"), "w", encoding="utf-8") as handle:
            handle.write(tex)
        command = ["pdflatex", "-no-shell-escape", "-interaction=nonstopmode", "-halt-on-error", "resume.tex"]
        try:
            result = subprocess.run(command, cwd=work, env=hardened_env(), capture_output=True, text=True,
                                    errors="replace", timeout=timeout)
        except subprocess.TimeoutExpired as err:
            raise CompileFailed("timeout", _tail(err.stdout)) from None
        pdf_path = os.path.join(work, "resume.pdf")
        if result.returncode != 0:
            raise CompileFailed("latex_error", _tail(result.stdout))
        if not os.path.exists(pdf_path):
            raise CompileFailed("no_pdf", _tail(result.stdout))
        with open(pdf_path, "rb") as handle:
            pdf = handle.read()
    return CompiledPdf(pdf, page_count(pdf))


def page_count(pdf):
    """The page count from the PDF's page tree: the root /Pages node's /Count is the largest."""
    counts = [int(a or b) for a, b in _PAGES.findall(pdf)]
    if not counts:
        raise CompileFailed("no_pdf", "No page tree found in the PDF")
    return max(counts)


def _tail(text):
    if isinstance(text, bytes):
        text = text.decode("utf-8", "replace")
    return (text or "")[-2000:]
