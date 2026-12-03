"""EB-T03: read the upload safely, one test group per acceptance criterion.

Uses the EB-T08 samples: each sample's expected outcome says whether reading
must reject it, and why.
"""
import subprocess
from pathlib import Path

import pytest

from experience_bank import sample_files
from reader import DANGEROUS_COMMANDS, Deadline, UploadRejected, read_upload

READ_REASONS = {"too_large", "not_utf8", "dangerous_command"}


def outcome(name):
    expected = sample_files.expected(name)
    if expected["outcome"] == "failed" and expected["reason"] in READ_REASONS:
        return expected["reason"], expected.get("command")
    return None


# Criterion 1: text only, never a TeX program --------------------------------------------------------

def test_1_reader_has_no_way_to_run_programs():
    source = (Path(__file__).parent / "reader.py").read_text(encoding="utf-8")
    for forbidden in ("import subprocess", "subprocess.", "os.system(", "popen(", "os.exec", "exec(", "eval("):
        assert forbidden not in source


@pytest.mark.parametrize("name", sample_files.names())
def test_1_reading_never_starts_a_process(name, monkeypatch):
    def refuse(*args, **kwargs):
        raise AssertionError("the reader started a process")
    monkeypatch.setattr(subprocess, "Popen", refuse)
    try:
        read_upload(sample_files.read(name))
    except UploadRejected:
        pass


def test_1_returns_the_decoded_text():
    upload = read_upload(sample_files.read("clean"))
    assert upload.text == sample_files.read("clean").decode("utf-8")


# Criterion 2: split at \begin{document}; reject dangerous commands in the body -------------------------

@pytest.mark.parametrize("name", sample_files.names())
def test_2_samples_get_their_expected_reading_outcome(name):
    expected = outcome(name)
    if expected is None:
        read_upload(sample_files.read(name))
    else:
        with pytest.raises(UploadRejected) as err:
            read_upload(sample_files.read(name))
        assert (err.value.reason, err.value.command) == expected


@pytest.mark.parametrize("command", DANGEROUS_COMMANDS)
def test_2_reason_names_the_command(command):
    with pytest.raises(UploadRejected) as err:
        read_upload(sample_files.read(f"dangerous_{command}"))
    assert err.value.reason == "dangerous_command" and err.value.command == "\\" + command
    assert str(err.value) == "dangerous_command: \\" + command


def test_2_unmodified_jake_preamble_is_accepted_and_ignored():
    upload = read_upload(sample_files.read("jake_preamble"))
    assert upload.has_document_environment and upload.body.startswith("\\begin{document}")
    assert "glyphtounicode" not in upload.body
    assert upload.text[upload.body_offset:] == upload.body


def test_2_preamble_only_dangers_are_ignored():
    assert "write18" not in read_upload(sample_files.read("preamble_dangerous")).body


def test_2_without_begin_document_the_whole_file_is_checked():
    upload = read_upload(rb"\section{Experience}" + b"\n" + rb"\item Built things" + b"\n")
    assert upload.body_offset == 0 and not upload.has_document_environment
    with pytest.raises(UploadRejected) as err:
        read_upload(rb"\section{Experience}" + b"\n" + rb"\input{secrets}" + b"\n")
    assert err.value.command == "\\input"


@pytest.mark.parametrize("text", [
    rb"\begin{document} Used \includegraphics{logo} and \readme here \end{document}",
    rb"\begin{document} A line break\\input data later \end{document}",
    rb"\begin{document} Escaped \\read is text \end{document}",
])
def test_2_lookalikes_are_not_dangerous(text):
    read_upload(text)


@pytest.mark.parametrize("text,command", [
    (rb"\begin{document} % \write18{ls} in a comment still counts \end{document}", "\\write18"),
    (rb"\begin{document} \input secrets \end{document}", "\\input"),
    (rb"\begin{document} \expandafter\csname foo\endcsname \end{document}", "\\csname"),
    (rb"\begin{document} \catcode`\@=11 \input{x} \end{document}", "\\catcode"),
])
def test_2_body_commands_are_caught_however_written(text, command):
    with pytest.raises(UploadRejected) as err:
        read_upload(text)
    assert err.value.command == command


def test_2_a_commented_out_begin_document_isnt_the_split():
    text = (rb"% \begin{document} in a comment" + b"\n" + rb"\input{glyphtounicode}" + b"\n"
            + rb"\begin{document}" + b"\nHi\n" + rb"\end{document}")
    upload = read_upload(text)
    assert upload.body.startswith("\\begin{document}\nHi")


# Criterion 3: too large, or not UTF-8 --------------------------------------------------------------

def test_3_over_1_mb_is_rejected():
    with pytest.raises(UploadRejected) as err:
        read_upload(sample_files.read("over_1mb"))
    assert err.value.reason == "too_large"


def test_3_exactly_1_mb_is_read():
    read_upload(b"x" * (1024 * 1024))


def test_3_invalid_utf8_is_rejected():
    with pytest.raises(UploadRejected) as err:
        read_upload(sample_files.read("invalid_utf8"))
    assert err.value.reason == "not_utf8"


# Criterion 4: a configured time limit, reported as timeout -------------------------------------------

class FakeClock:
    def __init__(self):
        self.now = 0.0

    def __call__(self):
        return self.now


def test_4_deadline_raises_timeout_after_the_limit():
    clock = FakeClock()
    deadline = Deadline(10, clock=clock)
    clock.now = 10.0
    deadline.check()
    clock.now = 10.01
    with pytest.raises(UploadRejected) as err:
        deadline.check()
    assert err.value.reason == "timeout"


def test_4_reading_reports_timeout_when_out_of_time():
    clock = FakeClock()
    deadline = Deadline(1, clock=clock)
    clock.now = 2.0
    with pytest.raises(UploadRejected) as err:
        read_upload(sample_files.read("clean"), deadline=deadline)
    assert err.value.reason == "timeout"


def test_4_limit_comes_from_configuration(monkeypatch):
    monkeypatch.setenv("PARSER_TIME_LIMIT_SECONDS", "3")
    deadline = Deadline.from_env()
    assert 2.5 < deadline.expires - deadline.clock() <= 3


def test_4_default_limit_is_10_seconds(monkeypatch):
    monkeypatch.delenv("PARSER_TIME_LIMIT_SECONDS", raising=False)
    deadline = Deadline.from_env()
    assert 9.5 < deadline.expires - deadline.clock() <= 10
