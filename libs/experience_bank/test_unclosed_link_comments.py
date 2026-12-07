r"""EB-T12: an unclosed \href or \url address is ordinary text, so later comments still count (EB-Q18)."""
import re

import pytest

from experience_bank import sample_files, strip_comments
from experience_bank.latex_text import _group_ends, comment_ranges

UNCLOSED = "\\url{https://example.com\nText\n% \\begin{document}\nMore"
_LINK = re.compile(r"\\(?:href|url)(?![A-Za-z])\s*\{")


def _old_comment_ranges(source):
    """Frozen copy of the pre-EB-T12 rule: an unclosed group runs to the end of the source."""
    def group_end(start):
        depth, i = 0, start
        while i < len(source):
            ch = source[i]
            if ch == "\\":
                i += 2
                continue
            if ch == "{":
                depth += 1
            elif ch == "}":
                depth -= 1
                if depth == 0:
                    return i + 1
            i += 1
        return len(source)

    ranges, i = [], 0
    while i < len(source):
        ch = source[i]
        if ch == "\\":
            link = _LINK.match(source, i)
            i = group_end(link.end() - 1) if link else i + 2
        elif ch == "%":
            nl = source.find("\n", i)
            end = len(source) if nl < 0 else nl
            ranges.append((i, end))
            i = end
        else:
            i += 1
    return ranges


def test_1_comment_after_an_unclosed_url_is_found_and_stripped():
    ranges = comment_ranges(UNCLOSED)
    assert [UNCLOSED[a:b] for a, b in ranges] == ["% \\begin{document}"]
    assert strip_comments(UNCLOSED) == "\\url{https://example.com\nText\n\nMore"


def test_1_same_for_an_unclosed_href():
    source = "\\href{https://example.com{x}\n% gone\n"
    assert strip_comments(source) == "\\href{https://example.com{x}\n\n"


@pytest.mark.parametrize("source,kept", [
    ("\\url{https://example.com/a\nb}\n% c", "\\url{https://example.com/a\nb}\n"),
    ("\\url{https://example.com/a%20b} % c", "\\url{https://example.com/a%20b} "),
    ("\\href{https://x/a%20b}{label % c}", "\\href{https://x/a%20b}{label "),
])
def test_2_closed_addresses_are_read_as_before(source, kept):
    assert strip_comments(source) == kept
    assert comment_ranges(source) == _old_comment_ranges(source)


def test_3_group_ends_reports_closed_groups_only():
    assert _group_ends("{abc") == {}
    assert _group_ends("{a{b}") == {2: 5}
    assert _group_ends("{a{b}}x") == {0: 6, 2: 5}
    assert _group_ends("{a\\}b}") == {0: 6}


def test_3_many_unclosed_groups_take_linear_time():
    import time

    n = 5000
    source = "\\url{a%b\n" * n + "% last"
    started = time.perf_counter()
    ranges = comment_ranges(source)
    assert time.perf_counter() - started < 2
    # Every `%` is a comment: each unclosed address is ordinary text.
    assert len(ranges) == n + 1
    assert [source[a:b] for a, b in ranges[:2]] == ["%b", "%b"]
    assert source[ranges[-1][0]:ranges[-1][1]] == "% last"


def test_3_scanning_resumes_right_after_the_opening_brace():
    # The `%` inside the unclosed address is itself a comment now, and so is the later one.
    source = "\\url{a%b\n% c"
    assert [source[a:b] for a, b in comment_ranges(source)] == ["%b", "% c"]


@pytest.mark.parametrize("name", sample_files.names())
def test_5_every_eb_t08_sample_is_unchanged(name):
    source = sample_files.read(name).decode("utf-8", errors="replace")
    assert comment_ranges(source) == _old_comment_ranges(source)
