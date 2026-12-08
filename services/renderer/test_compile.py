"""DEL-T02 criteria 2 to 4, and DEL-024: the checked, hardened compile.

The document check runs anywhere. The TeX tests need pdflatex, so they run in the
Renderer image, with the repository mounted:
  docker run --rm -v "$PWD:/repo" -w /repo/services/renderer --entrypoint sh froop-renderer -c \
    "pip install -q --target /tmp/pkgs pytest 'moto[dynamodb,s3]' && \
     PYTHONPATH=/tmp/pkgs:/repo/libs python -m pytest -q -p no:cacheprovider"
CI's unit-test job has no TeX, so those tests are skipped there.
"""
import os
import re
import shutil
import subprocess
import tempfile
import uuid
from pathlib import Path

import pytest

import compile as compile_module
from compile import CompileFailed, check_document, compile_pdf, hardened_env, page_count, timeout_from_env
from sanitize import sanitize_resume, sanitize_source
from template import PREAMBLE, build_document

needs_tex = pytest.mark.skipif(shutil.which("pdflatex") is None, reason="pdflatex isn't installed (runs in the image)")


def latex_doc(body):
    return PREAMBLE + "\n\\begin{document}\n" + body + "\n\\end{document}\n"


def raw(body, **kwargs):
    """A TeX-level compile with the document check skipped, to test TeX's own hardening."""
    return compile_pdf(latex_doc(body), unchecked_for_measurement=True, **kwargs)


# DEL-024: the document check (runs without TeX) -----------------------------------------------------------

@pytest.mark.parametrize("attack", [
    r"\input{/etc/passwd}", r"\input{/proc/self/environ}", r"\immediate\write18{ls}", r"\openin1=/etc/passwd",
    r"\verbatiminput{/etc/passwd}", r"\csname input\endcsname{x}", r"\catcode`\^=7", r"\def\x{y}",
    r"$x^^5cinput{/etc/passwd}$", r"\begin{verbatim}x\end{verbatim}",
])
def test_check_refuses_documents_that_could_read_files(attack):
    with pytest.raises(CompileFailed) as err:
        compile_pdf(latex_doc(attack))
    assert err.value.reason == "unsafe_document"


@pytest.mark.parametrize("attack", [r"\input{/proc/self/environ}", r"$x^^5cinput{/etc/passwd}$",
                                    r"\csname input\endcsname{x}", r"\verbatiminput{/etc/passwd}"])
def test_sanitized_attacks_pass_the_check_harmlessly(attack):
    check_document(latex_doc(sanitize_source(attack)))


def test_check_refuses_a_foreign_preamble():
    with pytest.raises(CompileFailed) as err:
        check_document("\\documentclass{article}\\begin{document}Hi\\end{document}")
    assert err.value.reason == "unsafe_document"


def test_check_accepts_what_build_document_writes():
    from test_template import bank_like
    check_document(build_document(sanitize_resume(bank_like())))


def test_pdflatex_gets_no_aws_credentials(monkeypatch):
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "secret")
    monkeypatch.setenv("AWS_SESSION_TOKEN", "token")
    env = hardened_env()
    assert not any(k.startswith("AWS_") for k in env)
    assert env["openout_any"] == "p" and env["openin_any"] == "p" and env["HOME"] == "/tmp"


# DEL-T01 criterion 5: only /tmp is writable in Lambda ----------------------------------------------------
# Image size, compile time and cold start are measured by hand (architecture.md, "DEL-T01 measurements");
# what follows checks, without TeX, that every place TeX writes is under /tmp.

TEX_WRITE_DIRS = ("TEXMFVAR", "TEXMFCACHE", "TEXMFCONFIG", "TEXMFHOME")


def test_t01_5_the_image_puts_every_tex_write_directory_under_tmp():
    dockerfile = (Path(__file__).parent / "Dockerfile").read_text(encoding="utf-8")
    final_stage = dockerfile.split("FROM ${BASE_IMAGE}", 1)[1]
    for name in TEX_WRITE_DIRS:
        match = re.search(rf"\b{name}=(\S+)", final_stage)
        assert match, f"{name} isn't set in the image's final stage"
        assert match.group(1).startswith("/tmp/"), f"{name}={match.group(1)} is outside /tmp"


def test_t01_5_pdflatex_sees_home_and_the_tex_write_directories_under_tmp(monkeypatch):
    for name in TEX_WRITE_DIRS:
        monkeypatch.setenv(name, f"/tmp/{name.lower()}")
    env = hardened_env()
    assert env["HOME"] == "/tmp"
    for name in TEX_WRITE_DIRS:
        assert env[name] == f"/tmp/{name.lower()}"
    # Every directory the environment names for writing is under /tmp.
    writable = [env[k] for k in ("HOME", *TEX_WRITE_DIRS)]
    assert all(v == "/tmp" or v.startswith("/tmp/") for v in writable)


def test_t01_5_the_work_directory_is_created_under_tmp_by_default(monkeypatch):
    seen = []
    real = tempfile.TemporaryDirectory

    def recording(*args, **kwargs):
        seen.append(kwargs.get("dir"))
        return real(*args, **{**kwargs, "dir": None})  # don't need a real /tmp here

    monkeypatch.setattr(compile_module.os.path, "isdir", lambda p: True)
    monkeypatch.setattr(compile_module.tempfile, "TemporaryDirectory", recording)
    monkeypatch.setattr(compile_module.subprocess, "run", lambda *a, **k: subprocess.CompletedProcess(a, 1, "", ""))
    with pytest.raises(CompileFailed):
        compile_pdf(latex_doc("Hello"))
    assert seen == ["/tmp"]


def test_t01_5_pdflatex_runs_inside_the_work_directory_it_made(monkeypatch, tmp_path):
    runs = []

    def fake_run(command, **kwargs):
        runs.append((kwargs["cwd"], kwargs["env"], os.path.isdir(kwargs["cwd"])))
        return subprocess.CompletedProcess(command, 1, "", "")

    monkeypatch.setattr(compile_module.subprocess, "run", fake_run)
    with pytest.raises(CompileFailed):
        compile_pdf(latex_doc("Hello"), workdir_parent=str(tmp_path))
    cwd, env, existed = runs[0]
    assert existed and Path(cwd).parent == tmp_path
    assert not Path(cwd).exists()  # removed afterwards, even when the compile failed
    assert env["HOME"] == "/tmp"


@needs_tex
def test_t01_5_a_compile_works_with_every_tex_write_directory_empty_and_elsewhere(monkeypatch, tmp_path):
    for name in TEX_WRITE_DIRS:
        monkeypatch.setenv(name, str(tmp_path / name.lower()))
    assert compile_pdf(latex_doc("Hello"), workdir_parent=str(tmp_path)).pages == 1


# Criterion 2: hardened settings, a temporary directory, a time limit -------------------------------------

def test_2_pdflatex_is_run_with_no_shell_escape_and_paranoid_file_access(monkeypatch, tmp_path):
    """The command line and environment pdflatex really gets, with no TeX needed."""
    calls = []

    def fake_run(command, **kwargs):
        calls.append((command, kwargs))
        return subprocess.CompletedProcess(command, 1, "", "")

    monkeypatch.setattr(compile_module.subprocess, "run", fake_run)
    monkeypatch.setenv("RENDER_COMPILE_TIMEOUT_SECONDS", "7")
    with pytest.raises(CompileFailed):
        compile_pdf(latex_doc("Hello"), workdir_parent=str(tmp_path))
    (command, kwargs), = calls
    assert command[0] == "pdflatex"
    assert "-no-shell-escape" in command and "-shell-escape" not in command
    assert "-shell-restricted" not in command
    assert kwargs["env"]["openin_any"] == "p"
    assert kwargs["env"]["openout_any"] == "p"
    assert kwargs["env"]["shell_escape"] == "f"
    assert kwargs["timeout"] == 7.0
    assert os.path.dirname(kwargs["cwd"]) == str(tmp_path)  # inside a temporary directory

def test_2_time_limit_defaults_to_20_seconds(monkeypatch):
    monkeypatch.delenv("RENDER_COMPILE_TIMEOUT_SECONDS", raising=False)
    assert timeout_from_env() == 20.0
    monkeypatch.setenv("RENDER_COMPILE_TIMEOUT_SECONDS", "5")
    assert timeout_from_env() == 5.0


@needs_tex
def test_2_a_compile_that_runs_too_long_is_stopped():
    with pytest.raises(CompileFailed) as err:
        raw(r"\loop\iftrue\repeat", timeout=2)
    assert err.value.reason == "timeout"


@needs_tex
def test_2_the_work_directory_is_removed(tmp_path):
    compile_pdf(latex_doc("Hello"), workdir_parent=str(tmp_path))
    assert list(tmp_path.iterdir()) == []


# Criterion 3: attacks have no side effect, and the render fails cleanly -----------------------------------

@needs_tex
def test_3_write18_runs_nothing_even_unchecked():
    marker = f"/tmp/froop-pwned-{uuid.uuid4().hex}"
    try:
        raw(r"\immediate\write18{touch " + marker + "}Hi")
    except CompileFailed:
        pass
    assert not os.path.exists(marker)


@needs_tex
def test_3_writing_outside_the_work_directory_is_refused_even_unchecked():
    target = f"/tmp/froop-evil-{uuid.uuid4().hex}.tex"
    try:
        raw(r"\immediate\openout1=" + target + r"\immediate\write1{x}\immediate\closeout1 Hi")
    except CompileFailed:
        pass
    assert not os.path.exists(target)


def test_3_reading_etc_passwd_fails_cleanly():
    with pytest.raises(CompileFailed) as err:
        compile_pdf(latex_doc(r"\input{/etc/passwd}"))
    assert err.value.reason == "unsafe_document" and "root:" not in err.value.log


@needs_tex
def test_3_a_latex_error_fails_cleanly_with_its_log():
    with pytest.raises(CompileFailed) as err:
        compile_pdf(latex_doc(r"\resumeItem"))
    assert err.value.reason == "latex_error" and err.value.log


# Criterion 4: the page count comes from the PDF ---------------------------------------------------------

@needs_tex
def test_4_page_count_is_read_from_the_pdf():
    one = raw("One page")
    two = raw("First page \\newpage Second page")
    assert (one.pages, two.pages) == (1, 2)
    assert page_count(two.pdf) == 2 and two.pdf.startswith(b"%PDF")


@needs_tex
def test_1_a_sanitized_link_keeps_its_target_in_the_pdf():
    """Luke Campbell's PR #22 review: `#` and `%` survive into the PDF's link, inside an argument too."""
    import re
    import zlib
    body = sanitize_source(r"\textbf{\href{https://example.com/#projects}{Portfolio}} "
                           r"\url{https://example.com/a\%20b\#frag} "
                           r"\href{https://example.com/raw%20pct}{Raw}")
    pdf = compile_pdf(latex_doc(body)).pdf
    streams = [pdf] + [zlib.decompress(m.group(1)) for m in re.finditer(rb"stream\r?\n(.*?)endstream", pdf, re.S)
                       if m.group(1)[:1] == b"x"]
    uris = set(re.findall(rb"/URI\s*\(([^)]*)\)", b"".join(streams)))
    assert {b"https://example.com/#projects", b"https://example.com/a%20b#frag",
            b"https://example.com/raw%20pct"} <= uris


@needs_tex
def test_4_the_template_renders_a_sample_bank():
    from test_template import bank_like
    assert compile_pdf(build_document(sanitize_resume(bank_like()))).pages == 1
