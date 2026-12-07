"""EB-T11: the reader uses the shared comment rule to find \\begin{document} (EB-Q17).

One test group per acceptance criterion. Criterion 4 compares the reader against a
frozen copy of the comment check it had before EB-T11, on every EB-T08 sample and on
the comment cases EB-T03's tests cover; test_reader.py (EB-T03) runs unchanged.
"""
import inspect
import re

import pytest

import reader
from experience_bank import latex_text, sample_files
from reader import read_upload

PREAMBLE_INPUT = rb"\documentclass{article}" + b"\n" + rb"\input{glyphtounicode}" + b"\n"


# Criterion 1: a raw-% link before \begin{document} on the same line doesn't hide it -----------------

@pytest.mark.parametrize("link", [
    rb"\href{https://example.com/a%20b}{My doc}",
    rb"\url{https://example.com/a%20b}",
])
def test_1_raw_percent_link_before_begin_document_on_the_same_line(link):
    text = PREAMBLE_INPUT + link + rb"\begin{document}" + b"\nHi\n" + rb"\end{document}" + b"\n"
    upload = read_upload(text)
    assert upload.has_document_environment
    assert upload.body.startswith("\\begin{document}\nHi")
    assert upload.text[:upload.body_offset].endswith(link.decode("utf-8"))
    assert "glyphtounicode" not in upload.body  # the preamble is still ignored (EB-026)


# Criterion 2: a real comment before \begin{document} on the same line still hides it ----------------

@pytest.mark.parametrize("before", [
    rb"% note ",
    rb"Text % note ",
    rb"\href{https://example.com/a%20b}{My doc} % note ",  # a comment after a link
    rb"\href{https://example.com/}{50% off} ",  # a % in a link label is a comment
    rb"% \href{https://example.com/a%20b}{My doc} ",  # a % before a link comments it out
])
def test_2_a_real_comment_before_begin_document_still_hides_it(before):
    text = before + rb"\begin{document} hidden" + b"\n" + rb"\begin{document}" + b"\nHi\n" + rb"\end{document}"
    upload = read_upload(text)
    assert upload.body.startswith("\\begin{document}\nHi")


def test_2_a_hidden_only_begin_document_means_no_document_environment():
    upload = read_upload(rb"Text % \begin{document}" + b"\n" + rb"\section{Experience}" + b"\n")
    assert not upload.has_document_environment and upload.body_offset == 0


def test_2_an_escaped_percent_doesnt_hide_it():
    upload = read_upload(rb"50\% off \begin{document}" + b"\nHi\n" + rb"\end{document}")
    assert upload.body.startswith("\\begin{document}\nHi")


# Criterion 3: the reader uses the package's comment_ranges, and _in_comment is gone ------------------

def test_3_reader_uses_the_package_function_not_a_copy():
    assert reader.comment_ranges is latex_text.comment_ranges
    assert "comment_ranges(text)" in inspect.getsource(reader._document_start)


def test_3_in_comment_is_removed():
    assert not hasattr(reader, "_in_comment")
    assert "_in_comment" not in inspect.getsource(reader)


def test_3_the_comments_are_found_once_per_upload(monkeypatch):
    calls = []

    def counting(source):
        calls.append(source)
        return latex_text.comment_ranges(source)

    monkeypatch.setattr(reader, "comment_ranges", counting)
    text = b"".join(rb"% \begin{document}" + b"\n" for _ in range(50)) + rb"\begin{document}" + b" Hi"
    assert read_upload(text).body == "\\begin{document} Hi"
    assert len(calls) == 1
    calls.clear()
    read_upload(b"No document environment, so no comment scan.")
    assert calls == []


# Criterion 4: every EB-T03 test and every EB-T08 sample gives the same result as before -------------

_BEGIN_DOCUMENT = re.compile(r"\\begin\s*\{document\}")


def _before_eb_t11(text):
    """The reader's document start before EB-T11, frozen here for comparison only."""
    def escaped(index):
        count = 0
        while index - count - 1 >= 0 and text[index - count - 1] == "\\":
            count += 1
        return count % 2 == 1

    def in_comment(index):
        line_start = text.rfind("\n", 0, index) + 1
        return any(text[i] == "%" and not escaped(i) for i in range(line_start, index))

    for match in _BEGIN_DOCUMENT.finditer(text):
        if not escaped(match.start()) and not in_comment(match.start()):
            return match.start()
    return None


def _result(data, document_start):
    if len(data) > reader.MAX_UPLOAD_BYTES:
        return "too_large"
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        return "not_utf8"
    offset = document_start(text)
    body = text[offset:] if offset is not None else text
    return offset, reader._first_dangerous_command(body)


@pytest.mark.parametrize("name", sample_files.names())
def test_4_every_sample_gives_the_same_document_start_and_rejection(name):
    data = sample_files.read(name)
    assert _result(data, reader._document_start) == _result(data, _before_eb_t11)


EB_T03_CASES = [
    rb"% \begin{document} in a comment" + b"\n" + rb"\input{glyphtounicode}" + b"\n" + rb"\begin{document}" + b"\nHi\n",
    rb"\section{Experience}" + b"\n" + rb"\input{secrets}" + b"\n",
    rb"\begin{document} % \write18{ls} in a comment still counts \end{document}",
    rb"\begin{document} A line break\\input data later \end{document}",
    rb"\\begin{document} an escaped line break isn't the split \input{x}",
    rb"50\% off \begin{document} \input{x}",
    rb"50\\% off \begin{document}" + b"\n" + rb"\input{x}",
    rb"\begin {document} spaced \end{document}",
]


@pytest.mark.parametrize("data", EB_T03_CASES)
def test_4_eb_t03_comment_cases_give_the_same_result(data):
    text = data.decode("utf-8")
    assert reader._document_start(text) == _before_eb_t11(text)



# EB-T12 criterion 4: an unclosed link address is ordinary text for the reader too ------------------

def test_eb_t12_4_reader_ignores_begin_document_in_a_comment_after_an_unclosed_address():
    text = rb"\url{https://example.com" + b"\n" + rb"% \begin{document}" + b"\nHi\n"
    assert not read_upload(text).has_document_environment
    assert reader._document_start(text.decode("utf-8")) is None
    real = text + rb"\begin{document}" + b"\nHi\n" + rb"\end{document}"
    assert read_upload(real).body.startswith(r"\begin{document}" + "\nHi")
