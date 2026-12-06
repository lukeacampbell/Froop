"""EB-T04: parse the header, sections, entries, bullets, and skills without an LLM.

Works on the body that reader.read_upload returns (EB-T03). Every `source` is an
exact slice of the uploaded file (criterion 6); `text` comes from the shared
EB-023 rules in experience_bank.latex_text. Sections whose heading isn't in the
dictionary, or whose content no rule can read, are returned as leftovers for
EB-T06. Nothing here calls Bedrock, and no student macro is expanded (EB-022).

Which `%` starts a comment is decided once per upload by the shared EB-023 rule 1
(experience_bank.latex_text.comment_ranges, the rule behind strip_comments), so the
scan and `text` can't disagree: a `%` in a `\\href` or `\\url` address isn't a
comment (EB-023 amendment A, EB-T10).
"""
import re
from bisect import bisect_right
from dataclasses import dataclass, field

from experience_bank import supported_templates
from experience_bank.latex_text import comment_ranges, to_text

from reader import Deadline

# Heading dictionary (EB-003, EB-016): lowercase heading text -> section category.
HEADINGS = {
    "education": ["education", "academic background", "academics", "education and training"],
    "experience": ["experience", "work experience", "professional experience", "employment",
                   "employment history", "work history", "relevant experience", "internships",
                   "industry experience", "research experience"],
    "projects": ["projects", "personal projects", "academic projects", "selected projects",
                 "technical projects", "software projects"],
    "technical_skills": ["technical skills", "skills", "technologies", "technical proficiencies",
                         "skills and technologies", "programming skills"],
    "awards": ["awards", "honors", "honors and awards", "awards and honors", "achievements"],
    "certifications": ["certifications", "certificates", "licenses and certifications"],
    "publications": ["publications", "papers", "selected publications"],
    "leadership": ["leadership", "leadership experience", "activities", "extracurriculars",
                   "leadership and activities", "extracurricular activities"],
}
_CATEGORY_OF = {heading: category for category, headings in HEADINGS.items() for heading in headings}

_MACROS = {name: count for t in supported_templates()["templates"] for name, count in t["macros"].items()}
_SECTION = re.compile(r"\\section\*?(?![A-Za-z])")
_END_DOCUMENT = re.compile(r"\\end\s*\{document\}")
_LIST_ENVIRONMENT = re.compile(r"\\(begin|end)\s*\{(itemize|enumerate)\}(\[[^\]]*\])?")


class Comments:
    """The comments in one upload's body, as the shared rule finds them (EB-T10 criterion 4)."""

    def __init__(self, text):
        ranges = comment_ranges(text)
        self._starts = [start for start, _ in ranges]
        self._ends = [end for _, end in ranges]

    def end_of(self, index):
        """Where the comment containing `index` ends (its line break), or None if it isn't in one."""
        k = bisect_right(self._starts, index) - 1
        return self._ends[k] if k >= 0 and index < self._ends[k] else None


@dataclass
class Span:
    """An exact slice of the uploaded file, and its plain text."""
    source: str
    start: int

    @property
    def text(self):
        return to_text(self.source)


@dataclass
class Entry:
    entry_type: str
    fields: dict
    bullets: list = field(default_factory=list)
    sub_entries: list = field(default_factory=list)


@dataclass
class Section:
    heading: Span
    category: str
    entries: list = field(default_factory=list)
    bullets: list = field(default_factory=list)
    skill_categories: list = field(default_factory=list)  # [(name Span, [skill Span])]

    def is_empty(self):
        return not (self.entries or self.bullets or self.skill_categories)


@dataclass
class Leftover:
    heading: Span
    source: Span
    reason: str  # unknown_heading or unparsed_content


@dataclass
class ParsedResume:
    header: Span = None
    sections: list = field(default_factory=list)
    leftovers: list = field(default_factory=list)

    @property
    def header_missing(self):
        return self.header is None


def parse_resume(upload, deadline=None):
    """Parse an Upload from reader.read_upload into a ParsedResume."""
    deadline = deadline or Deadline()
    text, base = upload.body, upload.body_offset
    comments = Comments(text)
    content_start = len("\\begin{document}") if upload.has_document_environment else 0
    if upload.has_document_environment:
        content_start = text.index("}", text.index("\\begin")) + 1
    # The first real \end{document}: one in a comment, or escaped, doesn't end the body.
    end = next((m for m in _END_DOCUMENT.finditer(text, content_start) if _is_command(text, m.start(), comments)), None)
    stop = end.start() if end else len(text)

    heads = [m for m in _SECTION.finditer(text, content_start, stop) if _is_command(text, m.start(), comments)]
    resume = ParsedResume()
    header_end = heads[0].start() if heads else stop
    resume.header = _span(text, base, content_start, header_end)

    for n, match in enumerate(heads):
        deadline.check()
        heading_group = _group_at(text, match.end(), comments)
        if heading_group is None:
            continue
        h_start, h_end, after = heading_group
        heading = Span(text[h_start:h_end], base + h_start)
        body_end = heads[n + 1].start() if n + 1 < len(heads) else stop
        body = _span(text, base, after, body_end)
        category = _CATEGORY_OF.get(heading.text.lower())
        if category is None:
            resume.leftovers.append(Leftover(heading, body, "unknown_heading"))
            continue
        section, residual = _parse_section(text, base, after, body_end, heading, category, deadline, comments)
        if section.is_empty():
            resume.leftovers.append(Leftover(heading, body, "unparsed_content"))
            continue
        resume.sections.append(section)
        if residual:
            resume.leftovers.append(Leftover(heading, residual, "unparsed_content"))
    return resume


def to_expected(resume):
    """The parse in the EB-T08 expected-output shape: the `text` of every item."""
    def entry(e):
        return {"entryType": e.entry_type, "fields": {k: v.text for k, v in e.fields.items()},
                "bullets": [b.text for b in e.bullets], "subEntries": [entry(s) for s in e.sub_entries]}

    return {
        "outcome": "leftovers" if resume.leftovers else "parsed",
        "headerMissing": resume.header_missing,
        "header": None if resume.header_missing else {"text": resume.header.text},
        "sections": [{"heading": s.heading.text, "category": s.category,
                      "entries": [entry(e) for e in s.entries], "bullets": [b.text for b in s.bullets],
                      "skillCategories": [{"name": name.text, "skills": [k.text for k in skills]}
                                          for name, skills in s.skill_categories]}
                     for s in resume.sections],
        "leftovers": [{"heading": left.heading.text, "reason": left.reason} for left in resume.leftovers],
    }


def all_spans(resume):
    """Every stored Span: the header, headings, fields, bullets, skills, and leftovers."""
    spans = [resume.header] if resume.header else []

    def entry(e):
        spans.extend(e.fields.values())
        spans.extend(e.bullets)
        for sub in e.sub_entries:
            entry(sub)

    for s in resume.sections:
        spans.append(s.heading)
        for e in s.entries:
            entry(e)
        spans.extend(s.bullets)
        for name, skills in s.skill_categories:
            spans.append(name)
            spans.extend(skills)
    for left in resume.leftovers:
        spans.extend([left.heading, left.source])
    return spans


# --- Sections --------------------------------------------------------------------------------

def _parse_section(text, base, start, end, heading, category, deadline, comments):
    section = Section(heading, category)
    if category == "technical_skills":
        section.skill_categories = _skill_lines(text, base, start, end, comments)
        if section.skill_categories:
            return section, None

    consumed = []  # (start, end) ranges the rules below read
    current, parent = None, None
    i = start
    while i < end:
        deadline.check()
        comment_end = comments.end_of(i) if text[i] == "%" else None
        if comment_end is not None:
            i = min(comment_end, end)
            continue
        if text[i] == "{":
            group = _group_at(text, i, comments)
            i = group[2] if group else i + 1
            continue
        if text[i] != "\\" or _is_escaped(text, i):
            i += 1
            continue
        name = _command_name(text, i)
        cmd_end = i + 1 + len(name)
        if name in _MACROS:
            args, after = _read_args(text, cmd_end, _MACROS[name], comments)
            if args is None:
                i = cmd_end
                continue
            spans = [Span(text[a:b], base + a) for a, b in args]
            if name == "resumeSubheading":
                current = Entry("education" if category == "education" else "role",
                                dict(zip(("topLeft", "topRight", "bottomLeft", "bottomRight"), spans)))
                parent = current
                section.entries.append(current)
            elif name == "resumeProjectHeading":
                current = Entry("project", dict(zip(("left", "right"), spans)))
                parent = current
                section.entries.append(current)
            elif name == "resumeSubSubheading":
                sub = Entry("subrole", dict(zip(("left", "right"), spans)))
                if parent is None:
                    section.entries.append(sub)
                    parent = sub
                else:
                    parent.sub_entries.append(sub)
                current = sub
            elif name in ("resumeItem", "resumeSubItem"):
                (current.bullets if current else section.bullets).append(_trimmed(spans[0]))
            elif name == "resumeSubHeadingListEnd":
                current, parent = None, None
            consumed.append((i, after))
            i = after
            continue
        if name == "item":
            item_start = _skip_optional(text, cmd_end, end)
            item_end = _item_end(text, item_start, end, comments)
            bullet = _span(text, base, item_start, item_end)
            if bullet:
                (current.bullets if current else section.bullets).append(bullet)
            consumed.append((i, item_end))
            i = item_end
            continue
        i = cmd_end
    return section, _residual(text, base, start, end, consumed)


def _skill_lines(text, base, start, end, comments):
    """`\\textbf{Name}{: value, value}` lines (EB-016). Splitting respects braces, escapes, and comments."""
    categories = []
    for match in re.finditer(r"\\textbf(?![A-Za-z])", text[start:end]):
        if not _is_command(text, start + match.start(), comments):
            continue
        at = start + match.end()
        name = _group_at(text, at, comments)
        if name is None:
            continue
        values = _group_at(text, name[2], comments)
        if values is None or not text[values[0]:values[1]].lstrip().startswith(":"):
            continue
        v_start = text.index(":", values[0]) + 1
        skills = [s for s in (_span(text, base, a, b) for a, b in _split_commas(text, v_start, values[1], comments)) if s]
        categories.append((Span(text[name[0]:name[1]], base + name[0]), skills))
    return categories


def _split_commas(text, start, end, comments):
    parts, depth, piece = [], 0, start
    i = start
    while i < end:
        ch = text[i]
        if ch == "\\":
            i += 2
            continue
        comment_end = comments.end_of(i) if ch == "%" else None
        if comment_end is not None:
            i = comment_end
            continue
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
        elif ch == "," and depth == 0:
            parts.append((piece, i))
            piece = i + 1
        i += 1
    parts.append((piece, end))
    return parts


def _residual(text, base, start, end, consumed):
    """Text in the section that no rule read, or None. Lists, layout, and comments don't count."""
    pieces, at = [], start
    for a, b in sorted(consumed):
        pieces.append(text[at:a])
        at = max(at, b)
    pieces.append(text[at:end])
    leftover = _LIST_ENVIRONMENT.sub(" ", "".join(pieces))
    if not re.search(r"\w", to_text(leftover)):
        return None
    span = _span(text, base, start, end)
    return span


# --- Low-level scanning ----------------------------------------------------------------------

def _span(text, base, start, end):
    """The trimmed slice text[start:end] as a Span, or None if it's only whitespace."""
    while start < end and text[start].isspace():
        start += 1
    while end > start and text[end - 1].isspace():
        end -= 1
    return Span(text[start:end], base + start) if start < end else None


def _trimmed(span):
    raw = span.source
    lead = len(raw) - len(raw.lstrip())
    return Span(raw.strip(), span.start + lead)


def _is_escaped(text, index):
    count = 0
    while index - count - 1 >= 0 and text[index - count - 1] == "\\":
        count += 1
    return count % 2 == 1


def _is_command(text, index, comments):
    return not _is_escaped(text, index) and comments.end_of(index) is None


def _command_name(text, i):
    j = i + 1
    while j < len(text) and text[j].isalpha():
        j += 1
    return text[i + 1:j]


def _group_at(text, i, comments):
    """(inner start, inner end, index after) for the {...} group at or after whitespace from i.

    A comment inside the group is skipped, so a brace in it doesn't count. A `%` in a link
    address isn't a comment (EB-023 amendment A), so it doesn't cut the group short.
    """
    while i < len(text) and text[i] in " \t\r\n":
        i += 1
    if i >= len(text) or text[i] != "{":
        return None
    depth, j = 0, i
    while j < len(text):
        ch = text[j]
        if ch == "\\":
            j += 2
            continue
        comment_end = comments.end_of(j) if ch == "%" else None
        if comment_end is not None:
            j = comment_end
            continue
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return i + 1, j, j + 1
        j += 1
    return None


def _read_args(text, i, count, comments):
    args = []
    for _ in range(count):
        group = _group_at(text, i, comments)
        if group is None:
            return None, i
        args.append((group[0], group[1]))
        i = group[2]
    return args, i


def _skip_optional(text, i, end):
    j = i
    while j < end and text[j] in " \t":
        j += 1
    if j < end and text[j] == "[":
        close = text.find("]", j, end)
        return end if close < 0 else close + 1
    return i


def _item_end(text, i, end, comments):
    """Where an \\item's text ends: the next \\item, list end, Jake macro, or section end."""
    pattern = re.compile(r"\\(item(?![A-Za-z])|end\s*\{(itemize|enumerate)\}|resume[A-Za-z]+)")
    j = i
    while True:
        match = pattern.search(text, j, end)
        if match is None:
            return end
        if _is_command(text, match.start(), comments):
            return match.start()
        j = match.end()
