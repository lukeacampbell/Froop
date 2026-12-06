"""EB-T09: keep `%` in link addresses when deriving `text` (EB-023 amendment A).

One test group per acceptance criterion, plus regression tests that the rest of
EB-023 rule 1 is unchanged. The Renderer's half of criterion 4 is tested in
services/renderer/test_sanitize.py, and the parser's half of criterion 3 in
services/parser/test_link_percent.py.
"""
import re

import pytest

import experience_bank
from experience_bank import latex_text, sample_files, strip_comments
from experience_bank.latex_text import to_text


# Criterion 1: a raw % in a link address stays in `text` -------------------------------------------

def test_1_url_keeps_its_whole_address():
    assert to_text(r"\url{https://example.com/a%20b}") == "https://example.com/a%20b"


def test_1_href_keeps_its_label_and_the_rest_of_the_line():
    assert to_text(r"\href{https://example.com/a%20b}{My doc} and more") == "My doc and more"


@pytest.mark.parametrize("source,expected", [
    (r"\href {https://example.com/%7Euser#top}{Home}", "Home"),  # space before the address
    ("\\href\n{https://example.com/a%20b}{Doc} after", "Doc after"),  # newline before the address
    (r"\url{https://example.com/a%20b?q=1%2C2}", "https://example.com/a%20b?q=1%2C2"),  # several
    (r"See \url{https://example.com/a%20b} and \href{https://example.com/c%20d}{this}",
     "See https://example.com/a%20b and this"),  # two links on one line
    (r"\textbf{\href{https://example.com/a%20b}{Bold doc}} end", "Bold doc end"),  # inside formatting
])
def test_1_other_link_spellings(source, expected):
    assert to_text(source) == expected


# Criterion 2: a % anywhere else still starts a comment --------------------------------------------

def test_2_percent_in_an_href_label_is_a_comment():
    assert to_text("\\href{https://example.com/a}{Site % hidden\n note} done") == "Site note done"


def test_2_percent_after_a_link_on_the_same_line_is_a_comment():
    assert to_text("\\url{https://example.com/a%20b} % my site\nNext") == "https://example.com/a%20b Next"
    assert to_text("\\href{https://example.com/a%20b}{Doc} % hidden\nNext") == "Doc Next"


def test_2_percent_before_a_link_comments_the_link_out():
    assert to_text("Text % \\href{https://example.com/a%20b}{hidden}\nMore") == "Text More"
    assert to_text("Text % \\url{https://example.com/a%20b}\nMore") == "Text More"


@pytest.mark.parametrize("source,expected", [
    ("\\hrefx{a%b}\nc", "a c"),  # not \href: a longer command name
    ("\\urlstyle{same%x}\nc", "same c"),  # not \url
    ("A\\\\url{a%b}\nc", "A urla c"),  # \\ is a line break, so "url{a" is ordinary text
    ("\\href", ""),  # a link with no address
    ("\\url x % note\ny", "x y"),  # no group after \url: the % is a comment
])
def test_2_only_a_link_address_is_exempt(source, expected):
    assert to_text(source) == expected


# Criterion 3: only `text` changes, and the new EB-T08 sample --------------------------------------

def test_3_strip_comments_copies_a_link_address_as_written():
    source = "\\href{https://example.com/a%20b}{Doc} % note\n\\url{https://example.com/c%20d}"
    assert strip_comments(source) == "\\href{https://example.com/a%20b}{Doc} \n\\url{https://example.com/c%20d}"


def _header_source(name):
    text = sample_files.read(name).decode("utf-8")
    body = text[text.find("\\begin{document}") + len("\\begin{document}"):]
    return body[:body.find("\\section")]


def test_3_new_sample_has_a_raw_percent_in_link_addresses():
    header = _header_source("link_percent")
    assert re.search(r"\\href\{[^}]*%[^}]*\}", header) and re.search(r"\\url\{[^}]*%[^}]*\}", header)
    assert "link_percent" in sample_files.names()


def test_3_new_sample_header_text_keeps_the_addresses_and_drops_the_comments():
    expected = sample_files.expected("link_percent")["header"]["text"]
    assert to_text(_header_source("link_percent")) == expected
    assert "https://example.com/cv%20v2" in expected and "Portfolio" in expected and "Talks and demos" in expected
    for commented in ("Old site", "hidden note", "not a comment"):
        assert commented not in expected


# Criterion 4: one helper decides which % starts a comment ------------------------------------------

def test_4_the_helper_is_exported_by_the_package():
    assert experience_bank.strip_comments is latex_text.strip_comments
    assert "strip_comments" in experience_bank.__all__


def test_4_to_text_uses_the_helper(monkeypatch):
    calls, original = [], latex_text.strip_comments

    def spy(source):
        calls.append(source)
        return original(source)

    monkeypatch.setattr(latex_text, "strip_comments", spy)
    assert to_text(r"\url{https://example.com/a%20b}") == "https://example.com/a%20b"
    assert calls == [r"\url{https://example.com/a%20b}"]


# Regression: the rest of rule 1 is unchanged -------------------------------------------------------

@pytest.mark.parametrize("source,expected", [
    (r"Grew revenue 20\% fast", "Grew revenue 20% fast"),  # an escaped % isn't a comment
    (r"\href{https://example.com/a\%20b}{Doc}", "Doc"),  # an escaped % in an address
    ("Shipped the beta % internal note\n two weeks early", "Shipped the beta two weeks early"),  # a real comment
    ("Line one%\nLine two", "Line one Line two"),  # % at the end of a line
    ("Ends with a comment %", "Ends with a comment"),  # % at the very end
    ("% the whole line\nKept", "Kept"),
    ("A \\\\% after a line break\nB", "A B"),  # \\ then % is still a comment
])
def test_regression_comment_rule_is_unchanged(source, expected):
    assert to_text(source) == expected


@pytest.mark.parametrize("source,expected", [
    ("Line one%\nLine two", "Line one\nLine two"),
    (r"20\% fast % note", r"20\% fast "),
    ("a % b\nc % d\ne", "a \nc \ne"),
])
def test_regression_strip_comments_keeps_newlines_and_escapes(source, expected):
    assert strip_comments(source) == expected
