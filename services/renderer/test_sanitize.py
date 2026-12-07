"""DEL-T02 criterion 1: sanitize item sources. Runs without TeX."""
import re

import pytest

from experience_bank import sample_files
from experience_bank.latex_text import to_text
from experience_bank.testing import sample_items
from sanitize import ALLOWED, TEMPLATE_MACROS, sanitize_resume, sanitize_source


def words(source):
    return re.findall(r"[A-Za-z0-9]+", to_text(source))


def item_sources():
    """Sources from the EB-T08 samples (header and every \\resumeItem argument) and the sample bank."""
    found = [i["source"] for i in sample_items("d") if "source" in i]
    for name in sample_files.names():
        if sample_files.expected(name)["outcome"] == "failed":
            continue
        text = sample_files.read(name).decode("utf-8")
        body = text[text.find("\\begin{document}"):]
        first = body.find("\\section")
        if first > 0:
            found.append(body[len("\\begin{document}"):first].strip())
        for match in re.finditer(r"\\resumeItem\{", body):
            depth, j = 1, match.end()
            while depth and j < len(body):
                depth += {"{": 1, "}": -1}.get(body[j], 0) if body[j - 1] != "\\" else 0
                j += 1
            found.append(body[match.end():j - 1])
    return found


SOURCES = item_sources()


@pytest.mark.parametrize("source", SOURCES)
def test_1_words_stay_the_same(source):
    assert words(sanitize_source(source)) == words(source)


def test_1_the_header_keeps_its_formatting_and_links():
    text = sample_files.read("clean").decode("utf-8")
    body = text[text.find("\\begin{document}") + len("\\begin{document}"):]
    header = sanitize_source(body[:body.find("\\section")])
    for kept in ("\\underline{", "\\Huge", "\\scshape", "\\href{mailto:alex@example.com}",
                 "\\href{https://example.com/alex}", "\\begin{center}", "\\end{center}", "\\\\", "$|$"):
        assert kept in header, kept


def test_1_allowed_commands_pass_through():
    source = r"\textbf{SQL} \emph{x} 40\% R\&D $\sim$ \vspace{-2pt} \url{https://example.com/a}"
    assert sanitize_source(source) == source


@pytest.mark.parametrize("source,expected", [
    (r"Built in \lang{Rust}{2021}", "Built in  {Rust} {2021} "),
    (r"Used \cpp{} daily", "Used  {}  daily"),
    (r"\color{red}{Danger}", " {red} {Danger} "),
])
def test_1_other_macros_keep_only_their_arguments(source, expected):
    assert sanitize_source(source) == expected


@pytest.mark.parametrize("attack", [
    r"\immediate\write18{rm -rf /}", r"\input{/etc/passwd}", r"\include{x}", r"\openin1=/etc/passwd",
    r"\immediate\openout1=/tmp/evil.tex", r"\read1 to \x", r"\catcode`\@=11", r"\csname foo\endcsname",
    r"\def\x{\x}\x", r"\newcommand{\y}{z}", r"\let\a=\b", r"\expandafter\csname input\endcsname{x}",
])
def test_1_dangerous_commands_never_survive(attack):
    clean = sanitize_source(attack)
    for name in ("write", "input", "include", "openin", "openout", "read", "catcode", "csname", "def",
                 "newcommand", "let", "expandafter", "immediate"):
        assert "\\" + name not in clean


def test_1_comments_are_dropped():
    assert sanitize_source("Shipped % \\write18{x}\n early") == "Shipped \n early"


@pytest.mark.parametrize("source,expected", [
    ("C# and AT&T", "C\\# and AT\\&T"),
    ("file_name", "file\\_name"),
    ("x^2", "x\\textasciicircum{}2"),
    ("$x_1^2$", "$x_1^2$"),
    ("open { brace", "open { brace}"),
    ("close } brace", "close  brace"),
    ("$unclosed math", "$unclosed math$"),
])
def test_1_stray_characters_cant_break_the_page(source, expected):
    assert sanitize_source(source) == expected


def test_1_links_have_no_commands_in_their_target():
    assert sanitize_source(r"\href{https://x.com/\input{a}}{site}") == r"\href{https://x.com/inputa}{site}"


@pytest.mark.parametrize("source,expected", [
    # Luke Campbell's PR #22 review: the fragment and percent-encoding used to be deleted.
    (r"\href{https://example.com/#projects}{Portfolio}", r"\href{https://example.com/\#projects}{Portfolio}"),
    (r"\href{https://example.com/\#projects}{Portfolio}", r"\href{https://example.com/\#projects}{Portfolio}"),
    (r"\href{https://example.com/a\%20b}{Doc}", r"\href{https://example.com/a\%20b}{Doc}"),
    (r"\url{https://example.com/a\%20b\#frag}", r"\url{https://example.com/a\%20b\#frag}"),
    (r"\url{https://example.com/q?x=1&y=~me}", r"\url{https://example.com/q?x=1&y=~me}"),
])
def test_1_links_keep_their_fragment_and_percent_encoding(source, expected):
    assert sanitize_source(source) == expected


@pytest.mark.parametrize("source,expected", [
    # Luke Campbell's second PR #22 review: a raw % in a link address isn't a comment.
    (r"\url{https://example.com/a%20b}", r"\url{https://example.com/a\%20b}"),
    (r"\href{https://example.com/a%20b}{My doc} and more",
     r"\href{https://example.com/a\%20b}{My doc} and more"),
    (r"\href {https://x.com/%7Euser#top}{Home}", r"\href{https://x.com/\%7Euser\#top}{Home}"),
    # A real comment is still removed, after a link or in its label.
    ("\\url{https://x.com/a%20b} % my site\nNext", "\\url{https://x.com/a\\%20b} \nNext"),
    ("\\href{https://x.com}{Site % note\n} done", "\\href{https://x.com}{Site \n} done"),
    # A link written inside a comment stays a comment.
    ("Text % \\href{https://x.com/a%20b}{hidden}\nMore", "Text \nMore"),
])
def test_1_a_raw_percent_in_a_link_address_is_kept(source, expected):
    assert sanitize_source(source) == expected


# EB-T09 criterion 4: the sanitizer and `text` share one comment helper ---------------------------

def test_eb_t09_4_sanitizer_uses_the_experience_bank_comment_helper(monkeypatch):
    import experience_bank
    import sanitize

    assert sanitize.strip_comments is experience_bank.strip_comments
    assert not hasattr(sanitize, "_strip_comments_keeping_links")  # the Renderer's own copy is gone
    calls = []
    monkeypatch.setattr(sanitize, "strip_comments", lambda s: calls.append(s) or s)
    sanitize_source("a % b")
    assert calls == ["a % b"]


@pytest.mark.parametrize("source", [
    r"\url{https://example.com/a%20b}",
    r"\href{https://example.com/a%20b}{My doc} and more",
    "\\href{https://example.com/a}{Site % hidden\n note} done",
    "\\url{https://example.com/a%20b} % my site\nNext",
    "Text % \\href{https://example.com/a%20b}{hidden}\nMore",
    "Grew 20\\% fast % note\nLine one%\nLine two",
])
def test_eb_t09_4_sanitizer_and_text_agree_on_comments(source):
    # The sanitized source keeps exactly the words `text` keeps: neither drops or keeps a comment the other doesn't.
    assert words(sanitize_source(source)) == words(source)


def test_1_unknown_environments_lose_their_markers_but_keep_text():
    assert sanitize_source(r"\begin{verbatim}keep me\end{verbatim}").split() == ["keep", "me"]


def test_1_allowed_set_is_template_macros_plus_allowed_commands():
    assert TEMPLATE_MACROS <= ALLOWED and {"textbf", "vspace", "href", "url", "sim"} <= ALLOWED
    assert not {"write", "input", "def", "csname"} & ALLOWED


def test_sanitize_resume_touches_only_sources():
    resume = {"header": {"source": "\\input{x}Alex", "text": "Alex"}, "sections": {"experience": [
        {"bullets": [{"source": "a\\def\\b{c}", "itemId": "d.1"}]}]}}
    clean = sanitize_resume(resume)
    assert clean["header"] == {"source": " {x} Alex", "text": "Alex"}
    assert clean["sections"]["experience"][0]["bullets"][0] == {"source": "a   {c} ", "itemId": "d.1"}


def test_eb_t12_4_comment_after_an_unclosed_url_is_stripped_like_strip_comments():
    from experience_bank import strip_comments
    source = "Text \\url{https://example.com\n% hidden words"
    assert "hidden" not in strip_comments(source)
    assert "hidden" not in sanitize_source(source)
