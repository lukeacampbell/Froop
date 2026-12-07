"""EB-T08: the synthetic sample resumes, one test group per acceptance criterion.

The parser (EB-T03, EB-T04) is tested against these files later; these tests
check the samples themselves: that they're synthetic, complete, and that every
expected `text` is consistent with its file.
"""
import re

import pytest

from experience_bank import sample_files, supported_templates

DANGEROUS = ["write18", "input", "include", "openin", "openout", "read", "catcode", "csname"]
CATEGORIES = {"education", "experience", "projects", "technical_skills", "awards", "certifications",
              "publications", "leadership", "other"}
ENTRY_TYPES = {"role", "education", "project", "subrole"}
REASONS = {"dangerous_command", "too_large", "not_utf8", "timeout"}
LEFTOVER_REASONS = {"unknown_heading", "unparsed_content"}


def body(name):
    """Everything from \\begin{document} on (EB-026), decoded as UTF-8."""
    text = sample_files.read(name).decode("utf-8")
    start = text.find("\\begin{document}")
    return text[start:] if start >= 0 else text


def preamble(name):
    text = sample_files.read(name).decode("utf-8")
    return text[: text.find("\\begin{document}")]


def texts_of(expected):
    """Every `text` value in an expected-output file."""
    found = []
    if expected.get("header"):
        found.append(expected["header"]["text"])

    def entry(e):
        found.extend(e["fields"].values())
        found.extend(e["bullets"])
        for sub in e["subEntries"]:
            entry(sub)

    for section in expected.get("sections", []):
        found.append(section["heading"])
        for e in section["entries"]:
            entry(e)
        found.extend(section["bullets"])
        for c in section["skillCategories"]:
            found.append(c["name"])
            found.extend(c["skills"])
    return found


PARSEABLE = [n for n in sample_files.names() if sample_files.expected(n)["outcome"] != "failed"]


# Criterion 1: synthetic, and shared from one folder ---------------------------------------------

def test_1_samples_live_in_the_shared_folder():
    assert sample_files.SAMPLES_DIR.name == "samples" and sample_files.SAMPLES_DIR.parent.name == "experience_bank"


@pytest.mark.parametrize("name", [n for n in sample_files.names() if n not in ("invalid_utf8", "over_1mb")])
def test_1_no_real_contact_details(name):
    text = body(name)
    emails = set(re.findall(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+", text))
    assert all(e.endswith("@example.com") for e in emails), emails
    phones = set(re.findall(r"\b\d{3}[-.]\d{4}\b", text))
    assert all(re.fullmatch(r"555-01\d\d", p) for p in phones), phones  # 555-0100 to 0199 are fictional
    urls = set(re.findall(r"https?://([^/}\s]+)", text))
    assert urls <= {"example.com"}, urls


def test_1_the_only_real_name_is_the_template_license_notice():
    # Jake's Resume is MIT licensed; its author credit stays in the preamble comment, never in a body.
    assert "Jake Gutierrez" in preamble("clean")
    assert all("Gutierrez" not in body(n) for n in sample_files.names() if n not in ("invalid_utf8", "over_1mb"))


# Criterion 2: the required files -------------------------------------------------------------------

def test_2_every_required_sample_exists():
    required = {"clean", "unrecognized_heading", "outside_macros", "over_1mb", "invalid_utf8", "no_header",
                "other_template", "subsubheading", "jake_preamble", "preamble_dangerous", "long", "eb023_rules"}
    required |= {f"dangerous_{c}" for c in DANGEROUS}
    assert required <= set(sample_files.names())


def test_2_clean_has_every_section_category():
    categories = {s["category"] for s in sample_files.expected("clean")["sections"]}
    assert categories == CATEGORIES - {"other"}


@pytest.mark.parametrize("command", DANGEROUS)
def test_2_each_dangerous_command_is_in_a_body(command):
    name = f"dangerous_{command}"
    assert "\\" + command in body(name)
    assert sample_files.expected(name) == {"outcome": "failed", "reason": "dangerous_command",
                                           "command": "\\" + command, "note": sample_files.expected(name)["note"]}


def test_2_dangerous_commands_only_in_the_preamble_still_parse():
    for command in ("write18", "input", "catcode"):
        assert "\\" + command in preamble("preamble_dangerous")
        assert "\\" + command not in body("preamble_dangerous")
    assert sample_files.expected("preamble_dangerous")["outcome"] == "parsed"


def test_2_jake_preamble_keeps_glyphtounicode():
    assert "\\input{glyphtounicode}" in preamble("jake_preamble")
    assert "\\input" not in body("jake_preamble")
    assert sample_files.expected("jake_preamble")["outcome"] == "parsed"


def test_2_over_1mb_and_invalid_utf8():
    big = sample_files.read("over_1mb")
    assert len(big) == sample_files.MAX_UPLOAD_BYTES + 1
    big.decode("utf-8")  # only the size is wrong
    with pytest.raises(UnicodeDecodeError):
        sample_files.read("invalid_utf8").decode("utf-8")
    assert sample_files.expected("over_1mb")["reason"] == "too_large"
    assert sample_files.expected("invalid_utf8")["reason"] == "not_utf8"


def test_2_no_header_starts_with_a_section():
    assert body("no_header").removeprefix("\\begin{document}").lstrip().startswith("\\section")
    assert sample_files.expected("no_header")["headerMissing"] is True


def test_2_other_template_uses_only_section_and_itemize():
    text = body("other_template")
    assert "\\resume" not in text and "\\section*" in text and "\\begin{itemize}" in text


def test_2_subsubheading_and_subitem():
    text = body("subsubheading")
    assert "\\resumeSubSubheading" in text and "\\resumeSubItem" in text


def test_2_long_needs_pruning():
    bullets = sum(len(e["bullets"]) for s in sample_files.expected("long")["sections"] for e in s["entries"])
    assert bullets >= 40


def test_2_eb023_sample_covers_each_rule():
    text = body("eb023_rules")
    for case in ["% internal", "\\href{", "\\url{", "\\textbf{", "\\hspace{", "\\vspace{", "\\$", "\\&", "\\#", "\\_",
                 "~", "---", "--", "``", "''", "$|$", "$\\sim$", "$\\cdot$", "$\\bullet$", "$\\alpha$", "\\cpp{}",
                 "\\lang{", "{nested}", "\\{braces\\}", "\\textbackslash{}", "\\begin{center}", "\\\\", "\\underline{", "\\Huge", "\\scshape"]:
        assert case in text, case


def test_2_samples_use_only_supported_macros():
    supported = {m for t in supported_templates()["templates"] for m in t["macros"]}
    for name in PARSEABLE:
        used = set(re.findall(r"\\(resume[A-Za-z]+)", body(name)))
        assert used <= supported, (name, used - supported)


# Criterion 3: an expected-output file for each sample --------------------------------------------

@pytest.mark.parametrize("name", sample_files.names())
def test_3_expected_output_has_the_agreed_shape(name):
    x = sample_files.expected(name)
    assert x["outcome"] in {"parsed", "leftovers", "failed"}
    if x["outcome"] == "failed":
        assert x["reason"] in REASONS
        return
    assert isinstance(x["headerMissing"], bool) and (x["header"] is None) == x["headerMissing"]
    for section in x["sections"]:
        assert section["category"] in CATEGORIES
        for e in section["entries"]:
            assert e["entryType"] in ENTRY_TYPES
    for leftover in x["leftovers"]:
        assert leftover["reason"] in LEFTOVER_REASONS and leftover["heading"] in body(name)
    assert (x["outcome"] == "leftovers") == bool(x["leftovers"])


@pytest.mark.parametrize("name", PARSEABLE)
def test_3_every_expected_word_is_in_the_file(name):
    """A cross-check on hand-written expectations: EB-023 only deletes markup, so every word survives."""
    text = body(name)
    for value in texts_of(sample_files.expected(name)):
        for word in re.findall(r"[A-Za-z0-9]+", value):
            assert word in text, (name, word, value)


def test_3_every_tex_file_has_an_expected_file():
    tex = {p.stem for p in sample_files.SAMPLES_DIR.glob("*.tex")}
    assert tex | set(sample_files.GENERATED) == set(sample_files.names())
