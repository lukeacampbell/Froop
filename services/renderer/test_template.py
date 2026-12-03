"""DEL-T01: the Froop resume template. Criteria 1 to 3 here; 4 and 5 need TeX (see the task status)."""
import re

import pytest

from experience_bank import supported_templates
from experience_bank.testing import sample_items
from template import PACKAGES, PREAMBLE, SECTION_ORDER, build_document


def bank_like():
    """The EB-T01 sample bank in get_bank's shape, built without a table."""
    import boto3
    from moto import mock_aws

    from experience_bank import ExperienceBank
    from experience_bank.testing import seed_bank
    from froop_keys.testing import create_table

    with mock_aws():
        dynamo = boto3.resource("dynamodb", region_name="us-east-1")
        table = dynamo.Table(create_table(dynamo.meta.client))
        seed_bank(table, "aaaaaaaa-0000-0000-0000-000000000001", "doc1")
        return ExperienceBank(table, None, "unused").get_bank("aaaaaaaa-0000-0000-0000-000000000001")


# Criterion 1: every supported macro is defined ------------------------------------------------------

@pytest.mark.parametrize("macro,args", [(m, n) for t in supported_templates()["templates"]
                                        for m, n in t["macros"].items()])
def test_1_every_supported_macro_is_defined_with_its_arguments(macro, args):
    match = re.search(r"\\newcommand\{\\" + macro + r"\}(\[(\d)\])?", PREAMBLE)
    assert match, f"\\{macro} isn't defined"
    assert int(match.group(2) or 0) == args


# Criterion 2: header first, then sections in order ---------------------------------------------------

def test_2_header_then_sections_in_the_agreed_order():
    resume = bank_like()
    resume["sections"] = dict(reversed(list(resume["sections"].items())))  # input order doesn't matter
    tex = build_document(resume)
    body = tex[tex.index("\\begin{document}"):]
    assert body.index("Alex Example") < body.index("\\section")
    headings = re.findall(r"\\section\{([^}]*)\}", body)
    assert headings == ["Education", "Experience", "Projects", "Technical Skills"]


def test_2_order_constant_matches_the_task():
    assert SECTION_ORDER == ["education", "experience", "projects", "technical_skills", "awards",
                             "certifications", "publications"]


def test_2_leadership_and_unlisted_sections_are_never_included():
    resume = {"header": None, "sections": {
        "leadership": [{"heading": {"source": "Leadership"}, "entries": [], "bullets": [{"source": "Led a club"}]}],
        "other": [{"heading": {"source": "Hobbies"}, "entries": [], "bullets": [{"source": "Chess"}]}],
        "awards": [{"heading": {"source": "Awards"}, "entries": [], "bullets": [{"source": "Dean's List"}]}]}}
    tex = build_document(resume)
    assert "Dean's List" in tex and "Led a club" not in tex and "Chess" not in tex


def test_2_entries_use_the_template_macros_with_item_sources():
    tex = build_document(bank_like())
    assert "\\resumeSubheading{Software Intern}{May 2025 -- Aug. 2025}{Sample Labs}{Remote}" in tex
    assert "\\resumeSubSubheading{Lead Intern}{Aug. 2025}" in tex
    assert "\\resumeProjectHeading{\\textbf{Gradebook} $|$ \\emph{Flask}}{2024}" in tex
    assert "\\resumeItem{Cut report time by 40\\% with \\textbf{Python}}" in tex
    assert "\\textbf{Languages}{: Python, C/C++}" in tex


def test_2_no_header_renders_without_one():
    resume = bank_like()
    resume["header"] = None
    body = build_document(resume).split("\\begin{document}")[1]
    assert body.lstrip().startswith("\\section{Education}")


# Criterion 3: only the packages in the Renderer image --------------------------------------------------

def test_3_only_the_listed_packages():
    used = re.findall(r"\\usepackage(?:\[[^\]]*\])?\{([^}]*)\}", PREAMBLE)
    assert sorted(used) == sorted(PACKAGES)
    assert re.findall(r"\\input\{([^}]*)\}", PREAMBLE) == ["glyphtounicode"]


def test_3_the_document_is_balanced():
    tex = build_document(bank_like())
    assert tex.count("\\begin{") == tex.count("\\end{")
    assert tex.count("\\resumeSubHeadingListStart") == tex.count("\\resumeSubHeadingListEnd")
    assert tex.count("\\resumeItemListStart") == tex.count("\\resumeItemListEnd")
