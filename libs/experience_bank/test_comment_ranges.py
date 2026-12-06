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
