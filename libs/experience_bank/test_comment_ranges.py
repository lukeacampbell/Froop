"""EB-T10 criterion 4, the package's half: `comment_ranges` is the rule behind `strip_comments`.

The parser's structure scan skips exactly these ranges (services/parser/test_structure_link_percent.py).
"""
import pytest

from experience_bank import sample_files, strip_comments
from experience_bank.latex_text import comment_ranges


def test_eb_t10_4_ranges_start_at_the_percent_and_end_at_the_line_break():
    source = "a % one\nb \\url{x%20y} % two"
    assert comment_ranges(source) == [(2, 7), (22, 27)]
    assert [source[a:b] for a, b in comment_ranges(source)] == ["% one", "% two"]


@pytest.mark.parametrize("source", [
    r"\url{https://example.com/a%20b} % note",
    r"\href{https://example.com/a%20b}{label % note}",
    r"% \href{https://example.com/a%20b}{gone}",
    r"100\% and \\% a comment",
    "no comment at all",
] + [sample_files.read(n).decode("utf-8") for n in ("clean", "link_percent", "link_percent_items")])
def test_eb_t10_4_strip_comments_removes_exactly_the_ranges(source):
    kept, at = [], 0
    for start, end in comment_ranges(source):
        kept.append(source[at:start])
        at = end
    assert "".join(kept) + source[at:] == strip_comments(source)


# EB-T12 (EB-Q18): an unclosed \href{ or \url{ address is ordinary text ------------------------------

from experience_bank.latex_text import _group_end  # noqa: E402

UNCLOSED = r"\url{https://example.com" + "\nx\n" + r"% \begin{document}" + "\ny"


def test_eb_t12_1_a_comment_after_an_unclosed_address_is_found_and_stripped():
    ranges = comment_ranges(UNCLOSED)
    assert [UNCLOSED[a:b] for a, b in ranges] == [r"% \begin{document}"]
    assert "begin{document}" not in strip_comments(UNCLOSED)


@pytest.mark.parametrize("source", [
    r"\url{https://example.com/a" + "\n b} % note",
    r"\href{https://example.com/a%20b}{x}",
    r"\url{https://example.com/a%20b" + "\n}",
])
def test_eb_t12_2_closed_addresses_are_read_as_before(source):
    assert [source[a:b] for a, b in comment_ranges(source)] == (["% note"] if "note" in source else [])


def test_eb_t12_3_group_end_reports_an_unclosed_group_and_scanning_resumes_after_the_brace():
    assert _group_end("{abc", 0) is None
    assert _group_end("{a{b}", 0) is None
    assert _group_end("{a{b}}x", 0) == 6
    source = r"\href{a%b"
    assert comment_ranges(source) == [(7, 9)]
    assert comment_ranges(r"\url {a % c" + "\n") == [(8, 11)]


@pytest.mark.parametrize("name", sample_files.names())
def test_eb_t12_5_samples_are_unchanged(name):
    source = sample_files.read(name).decode("utf-8", "replace")
    old = _old_comment_ranges(source)
    assert comment_ranges(source) == old


def _old_comment_ranges(source):
    """The rule before EB-T12 (an unclosed group ran to the end), frozen for the comparison."""
    from experience_bank.latex_text import _LINK
    ranges, i = [], 0
    while i < len(source):
        ch = source[i]
        if ch == "\\":
            link = _LINK.match(source, i)
            if link:
                end = _group_end(source, link.end() - 1)
                i = len(source) if end is None else end
            else:
                i += 2
        elif ch == "%":
            nl = source.find("\n", i)
            end = len(source) if nl < 0 else nl
            ranges.append((i, end))
            i = end
        else:
            i += 1
    return ranges
