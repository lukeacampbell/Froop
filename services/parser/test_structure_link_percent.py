"""EB-T10: keep `%` in link addresses in the parser's structure scan (EB-Q16).

One test group per acceptance criterion. The new EB-T08 sample is
`link_percent_items`; its expected output is also checked by test_structure.py
(every sample) and its bank fixture by test_bank_fixtures.py.
"""
import hashlib
import json

import pytest

import structure
from experience_bank import latex_text, sample_files, strip_comments
from reader import read_upload
from structure import Comments, all_spans, parse_resume, to_expected

PARSEABLE = [n for n in sample_files.names() if sample_files.expected(n)["outcome"] != "failed"]


def parse_text(body):
    upload = read_upload(("\\begin{document}\n" + body + "\n\\end{document}\n").encode("utf-8"))
    return upload, parse_resume(upload)


def experience(*items):
    return ("\\section{Experience}\n\\resumeSubHeadingListStart\n"
            + "\n".join(items) + "\n\\resumeSubHeadingListEnd")


def skills(*lines):
    return ("\\section{Technical Skills}\n\\begin{itemize}\n\\small{\\item{\n"
            + " \\\\\n".join(lines) + "\n}}\n\\end{itemize}")


def assert_exact_spans(upload, resume):
    for span in all_spans(resume):
        assert upload.text[span.start:span.start + len(span.source)] == span.source


# Criterion 1: a raw-% \url inside a \resumeItem is one bullet -------------------------------------

def test_1_url_in_resume_item_is_one_bullet_and_not_a_leftover():
    item = r"\resumeItem{Notes at \url{https://example.com/a%20b} for the team}"
    upload, resume = parse_text(experience(item))
    assert resume.leftovers == []
    [section] = resume.sections
    [bullet] = section.bullets
    assert bullet.text == "Notes at https://example.com/a%20b for the team"
    assert bullet.source == r"Notes at \url{https://example.com/a%20b} for the team"
    assert_exact_spans(upload, resume)


# Criterion 2: \href in a \resumeItem, a \resumeSubheading argument, and a skills line ---------------

def test_2_href_in_resume_item():
    upload, resume = parse_text(experience(r"\resumeItem{See \href{https://example.com/a%20b}{label} today}"))
    assert resume.leftovers == []
    assert [b.text for b in resume.sections[0].bullets] == ["See label today"]
    assert_exact_spans(upload, resume)


def test_2_href_in_resume_subheading_argument():
    body = experience(r"\resumeSubheading{\href{https://example.com/acme%20labs}{Acme Labs}}{Springfield, ST}"
                      "\n{Intern}{2026}",
                      r"\resumeItemListStart",
                      r"\resumeItem{Built a \url{https://example.com/x%2Fy} checker}",
                      r"\resumeItemListEnd")
    upload, resume = parse_text(body)
    assert resume.leftovers == []
    [entry] = resume.sections[0].entries
    assert {k: v.text for k, v in entry.fields.items()} == {
        "topLeft": "Acme Labs", "topRight": "Springfield, ST", "bottomLeft": "Intern", "bottomRight": "2026"}
    assert entry.fields["topLeft"].source == r"\href{https://example.com/acme%20labs}{Acme Labs}"
    assert [b.text for b in entry.bullets] == ["Built a https://example.com/x%2Fy checker"]
    assert_exact_spans(upload, resume)


def test_2_href_in_skills_line():
    upload, resume = parse_text(skills(r"\textbf{Languages}{: Python, \href{https://example.com/go%20lang}{Go}, SQL}",
                                       r"\textbf{Tools}{: Git}"))
    assert resume.leftovers == []
    lines = [(name.text, [s.text for s in values]) for name, values in resume.sections[0].skill_categories]
    assert lines == [("Languages", ["Python", "Go", "SQL"]), ("Tools", ["Git"])]
    assert_exact_spans(upload, resume)


# Criterion 3: a % anywhere else in a macro argument still starts a comment ------------------------

@pytest.mark.parametrize("item,expected", [
    # after a link on the same line: the comment hides the brace, so the argument goes on
    ("\\resumeItem{Linked \\href{https://example.com/a%20b}{the runbook} % note }\n from every alert}",
     "Linked the runbook from every alert"),
    # in an \href label
    ("\\resumeItem{Read the \\href{https://example.com/a%20b}{team % note }\n FAQ} weekly}", "Read the team FAQ weekly"),
    # before a link, which comments the link out
    ("\\resumeItem{Fixed the build % \\url{https://example.com/a%20b}}\n in one week}", "Fixed the build in one week"),
    # with no link at all, as before
    ("\\resumeItem{Kept 100\\% of it % not this }\n current}", "Kept 100% of it current"),
])
def test_3_percent_elsewhere_in_a_resume_item_is_a_comment(item, expected):
    upload, resume = parse_text(experience(item))
    assert resume.leftovers == []
    assert [b.text for b in resume.sections[0].bullets] == [expected]
    assert_exact_spans(upload, resume)


def test_3_percent_in_a_resume_subheading_argument_is_a_comment():
    body = experience("\\resumeSubheading{Acme % Labs}\n}{Springfield}{Intern}{2026}")
    _, resume = parse_text(body)
    assert resume.sections[0].entries[0].fields["topLeft"].text == "Acme"


def test_3_comment_in_a_skills_line_hides_its_commas():
    upload, resume = parse_text(skills("\\textbf{Tools}{: Git, Docker % , Kubernetes\n , Terraform}"))
    [(name, values)] = resume.sections[0].skill_categories
    assert [v.text for v in values] == ["Git", "Docker", "Terraform"]
    assert_exact_spans(upload, resume)


def test_3_a_commented_out_skills_line_is_not_a_category():
    _, resume = parse_text(skills(r"\textbf{Tools}{: Git}", r"% \textbf{Old}{: Perl}"))
    assert [name.text for name, _ in resume.sections[0].skill_categories] == ["Tools"]


# Criterion 4: the scan uses the same rule as strip_comments ----------------------------------------

def test_4_the_scan_uses_the_shared_rule_not_a_copy():
    assert structure.comment_ranges is latex_text.comment_ranges


SNIPPETS = [
    r"\url{https://example.com/a%20b} % note",
    r"\href{https://example.com/a%20b}{label % note}",
    r"% \href{https://example.com/a%20b}{gone}",
    r"\href {https://example.com/{a%20b}}{nested braces} %x",
    r"100\% and \\% a comment after a line break",
    r"\url{https://example.com/unclosed%20",
    r"\hrefx{a%b}",
]


@pytest.mark.parametrize("text", SNIPPETS + [sample_files.read(n).decode("utf-8") for n in PARSEABLE])
def test_4_the_scan_skips_exactly_what_strip_comments_removes(text):
    comments = Comments(text)
    kept = "".join(ch for i, ch in enumerate(text) if comments.end_of(i) is None)
    assert kept == strip_comments(text)


# Criterion 5: the new sample, and every existing sample unchanged ---------------------------------

def test_5_new_sample_has_a_raw_percent_link_in_a_resume_item():
    upload = read_upload(sample_files.read("link_percent_items"))
    resume = parse_resume(upload)
    assert resume.leftovers == []
    bullets = resume.sections[0].entries[0].bullets
    assert r"\url{https://example.com/a%20b}" in bullets[0].source
    assert bullets[0].text == "Notes at https://example.com/a%20b for the team"
    expected = sample_files.expected("link_percent_items")
    expected.pop("note")
    assert to_expected(resume) == expected
    assert_exact_spans(upload, resume)


# Every stored span (start offset and source) of each sample that existed before EB-T10, as the
# parser produced it before this change: a sha256 of [[start, source], ...], first 16 hex digits.
SPANS_BEFORE_EB_T10 = {
    "clean": "09a4d18e151aa688",
    "eb023_rules": "4cb2843753863616",  # EB-T08: the sample gained a bullet for `\{`, `\}`, `\textbackslash`; the old bullets' spans are unchanged
    "jake_preamble": "54926112b3939116",
    "link_percent": "5378fd2b450ab60a",
    "long": "b6c44cd29c232815",
    "no_header": "f2d135331b6af4fb",
    "other_template": "ddbd5f0c2c0a3b42",
    "outside_macros": "5a8962ea5a4f86ec",
    "preamble_dangerous": "4cd27083171680a4",
    "subsubheading": "985537e8ae5c5e2e",
    "unrecognized_heading": "d7efb54103daa4bd",
}


@pytest.mark.parametrize("name", sorted(SPANS_BEFORE_EB_T10))
def test_5_existing_samples_keep_their_spans_and_expected_output(name):
    resume = parse_resume(read_upload(sample_files.read(name)))
    data = json.dumps([[s.start, s.source] for s in all_spans(resume)], ensure_ascii=False)
    assert hashlib.sha256(data.encode()).hexdigest()[:16] == SPANS_BEFORE_EB_T10[name]
    expected = sample_files.expected(name)
    expected.pop("note", None)
    assert to_expected(resume) == expected
