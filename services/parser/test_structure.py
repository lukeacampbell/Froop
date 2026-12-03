"""EB-T04: parse without an LLM, one test group per acceptance criterion.

Most criteria are checked against the EB-T08 samples and their expected outputs.
"""
import pytest

import structure
from experience_bank import sample_files, supported_templates
from reader import Deadline, UploadRejected, read_upload
from structure import all_spans, parse_resume, to_expected

PARSEABLE = [n for n in sample_files.names() if sample_files.expected(n)["outcome"] != "failed"]


def parse(name):
    upload = read_upload(sample_files.read(name))
    return upload, parse_resume(upload)


def parse_text(body):
    upload = read_upload(("\\begin{document}\n" + body + "\n\\end{document}\n").encode("utf-8"))
    return parse_resume(upload)


# Criterion 1: the header block ---------------------------------------------------------------------

def test_1_header_between_begin_document_and_first_section():
    _, resume = parse("clean")
    assert resume.header.text == "Alex Example 555-0100 | alex@example.com | example.com/alex"
    assert resume.header.source.startswith("\\begin{center}") and resume.header.source.endswith("\\end{center}")


def test_1_missing_header_is_noted_and_still_parsed():
    _, resume = parse("no_header")
    assert resume.header_missing and resume.sections


EXPERIENCE = "\\section{Experience}\n\\resumeSubHeadingListStart\n\\resumeItem{Did a thing}\n\\resumeSubHeadingListEnd"


@pytest.mark.parametrize("example", ["% example \\end{document}", "Type \\\\end{document} literally"])
def test_1_a_commented_or_escaped_end_document_is_not_the_end(example):
    """Luke Campbell's PR #19 review: a commented \\end{document} silently dropped every section."""
    resume = parse_text(example + "\n" + EXPERIENCE)
    assert [s.category for s in resume.sections] == ["experience"]
    assert not resume.leftovers


def test_1_text_after_the_real_end_document_is_ignored():
    text = "\\begin{document}\nName\n" + EXPERIENCE + "\n\\end{document}\n\\section{Hobbies}\nNot in the resume\n"
    resume = parse_resume(read_upload(text.encode("utf-8")))
    assert [s.category for s in resume.sections] == ["experience"]
    assert not resume.leftovers


# Criterion 2: sections and the heading dictionary ------------------------------------------------

@pytest.mark.parametrize("heading", ["Work Experience", "Professional Experience", "Employment", "EXPERIENCE"])
def test_2_heading_variants_map_to_experience(heading):
    resume = parse_text(f"\\section{{{heading}}}\n\\resumeSubHeadingListStart\n\\resumeItem{{Did a thing}}\n"
                        "\\resumeSubHeadingListEnd")
    assert [s.category for s in resume.sections] == ["experience"]


def test_2_starred_sections_count():
    assert [s.category for s in parse("other_template")[1].sections] == ["experience", "projects"]


def test_2_unknown_headings_are_left_for_eb_t06():
    _, resume = parse("unrecognized_heading")
    assert [(left.heading.text, left.reason) for left in resume.leftovers] == [("Hackathons", "unknown_heading")]
    assert "Example Hacks" in resume.leftovers[0].source.source


def test_2_known_heading_with_unreadable_content_is_a_leftover():
    _, resume = parse("outside_macros")
    assert [(left.heading.text, left.reason) for left in resume.leftovers] == [("Experience", "unparsed_content")]


# Criterion 3: Jake's Resume entries --------------------------------------------------------------

def test_3_subheadings_become_roles_and_education_entries():
    _, resume = parse("clean")
    by_category = {s.category: s for s in resume.sections}
    assert [e.entry_type for e in by_category["experience"].entries] == ["role", "role"]
    assert [e.entry_type for e in by_category["education"].entries] == ["education"]
    assert by_category["experience"].entries[0].fields["topLeft"].text == "Software Engineering Intern"


def test_3_project_headings_become_projects():
    _, resume = parse("clean")
    project = next(s for s in resume.sections if s.category == "projects").entries[0]
    assert project.entry_type == "project" and project.fields["left"].text == "Gradebook | Flask, PostgreSQL"


def test_3_bullets_stay_in_their_original_order():
    _, resume = parse("long")
    role = resume.sections[0].entries[0]
    assert [b.text.split()[2] for b in role.bullets] == ["1", "2", "3", "4", "5", "6"]


def test_3_subsubheading_is_a_further_role_and_subitem_a_bullet():
    _, resume = parse("subsubheading")
    role = resume.sections[0].entries[0]
    sub = role.sub_entries[0]
    assert sub.entry_type == "subrole" and sub.fields["left"].text == "Returning Software Engineering Intern"
    assert [b.text for b in sub.bullets] == ["Led the move of nightly jobs to a queue", "Mentored two new interns"]


# Criterion 4: skills -------------------------------------------------------------------------------

def test_4_skill_lines_become_categories_and_skills():
    _, resume = parse("clean")
    skills = next(s for s in resume.sections if s.category == "technical_skills").skill_categories
    assert [(n.text, [k.text for k in ks]) for n, ks in skills] == [
        ("Languages", ["Python", "Java", "C/C++", "SQL"]),
        ("Frameworks", ["Flask", "Node.js", "React"]),
        ("Developer Tools", ["Git", "Docker", "VS Code"])]


def test_4_splitting_respects_braces_and_escapes():
    resume = parse_text(r"\section{Skills}" + "\n" + r"\textbf{Misc}{: {Go, Rust}, R\&D tools, C\#}")
    name, skills = resume.sections[0].skill_categories[0]
    assert [k.text for k in skills] == ["Go, Rust", "R&D tools", "C#"]


# Criterion 5: custom macros are never expanded ----------------------------------------------------

def test_5_custom_macros_stay_in_source_and_keep_argument_text():
    _, resume = parse("eb023_rules")
    bullet = next(b for b in resume.sections[0].entries[0].bullets if "\\cpp" in b.source)
    assert bullet.source == r"Built tools in \cpp{} and \lang{Rust}{2021}"
    assert bullet.text == "Built tools in and Rust 2021"


def test_5_a_newcommand_in_the_preamble_is_ignored():
    text = (r"\newcommand{\me}{Alex Example}" + "\n" + r"\begin{document}" + "\n" + r"\section{Experience}" + "\n"
            + r"\resumeSubHeadingListStart" + "\n" + r"\resumeItem{Wrote it with \me}" + "\n"
            + r"\resumeSubHeadingListEnd" + "\n" + r"\end{document}")
    resume = parse_resume(read_upload(text.encode("utf-8")))
    assert resume.sections[0].bullets[0].text == "Wrote it with"


# Criterion 6: every source is an exact span of the upload -----------------------------------------

@pytest.mark.parametrize("name", PARSEABLE)
def test_6_every_source_appears_exactly_in_the_upload(name):
    upload, resume = parse(name)
    for span in all_spans(resume):
        assert upload.text[span.start:span.start + len(span.source)] == span.source


# Criterion 7: duplicates are kept ------------------------------------------------------------------

def test_7_repeated_bullets_are_separate_items():
    resume = parse_text("\\section{Experience}\n\\resumeSubHeadingListStart\n\\resumeItem{Same line}\n"
                        "\\resumeItem{Same line}\n\\resumeSubHeadingListEnd")
    bullets = resume.sections[0].bullets
    assert [b.text for b in bullets] == ["Same line", "Same line"] and bullets[0].start != bullets[1].start


# Criterion 8: the macro list comes from supported_templates() ---------------------------------------

def test_8_parser_macros_are_the_shared_list():
    shared = {name: count for t in supported_templates()["templates"] for name, count in t["macros"].items()}
    assert structure._MACROS == shared


# Criterion 9: text follows EB-023, and every sample matches its expected output --------------------

@pytest.mark.parametrize("name", sample_files.names())
def test_9_every_sample_matches_its_expected_output(name):
    expected = sample_files.expected(name)
    expected.pop("note", None)
    try:
        got = to_expected(parse_resume(read_upload(sample_files.read(name))))
    except UploadRejected as err:
        got = {"outcome": "failed", "reason": err.reason, **({"command": err.command} if err.command else {})}
    assert got == expected


# The shared time limit (EB-T03 criterion 4) also bounds parsing ------------------------------------

def test_parsing_stops_at_the_deadline():
    upload = read_upload(sample_files.read("long"))
    ticks = iter(range(1000))
    deadline = Deadline(3, clock=lambda: next(ticks))
    with pytest.raises(UploadRejected) as err:
        parse_resume(upload, deadline)
    assert err.value.reason == "timeout"
