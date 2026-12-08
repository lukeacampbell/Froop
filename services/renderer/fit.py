"""DEL-T03: fit each resume to one page (DEL-005, DEL-013, DEL-015, DEL-016).

`fit_resume(bank, ranking)` picks what goes on the page and renders it:
1. Required items: the header, every education entry, and the top-ranked role
   with its top bullet.
2. Fill: the candidate with the highest effective score (score x decay^n, where
   n is the bullets already taken from that entry) that still fits the line
   estimate. Awards, Certifications, and Publications are considered only once
   nothing from the likely sections fits. Leadership and unlisted sections never go in.
3. Render and prune: while the PDF runs over one page, remove the included
   candidate with the lowest effective score (never a required one), then render again.

`bank` is experience_bank's get_bank result; `ranking` is the JDM-I03 render
payload (rankedExperiences, rankedProjects, skills, and the optional rankedSectionBullets, DEL-T08). Settings are environment
variables, so they can be tuned without a code change (OPS-I01).
"""
import json
import math
import os
import time
from dataclasses import dataclass, field

LIKELY = ("experience", "projects", "technical_skills")
POSSIBLE = ("awards", "certifications", "publications")


@dataclass(frozen=True)
class FitSettings:
    decay: float = 0.85
    line_budget: int = 56  # calibrated 2026-12-02 (DEL-T03 criterion 6): 58 overflows the long sample
    chars_per_line: int = 95
    header_lines: int = 4
    section_lines: int = 2
    role_lines: int = 2
    small_heading_lines: int = 1  # project and sub-role headings
    max_attempts: int = 5

    @classmethod
    def from_env(cls):
        env = os.environ.get
        return cls(decay=float(env("FIT_DECAY", cls.decay)),
                   line_budget=int(env("FIT_LINE_BUDGET", cls.line_budget)),
                   chars_per_line=int(env("FIT_CHARS_PER_LINE", cls.chars_per_line)),
                   max_attempts=int(env("FIT_MAX_ATTEMPTS", cls.max_attempts)))


class FitFailed(Exception):
    """The resume still ran over one page after the last allowed attempt."""

    def __init__(self, attempts, pages):
        self.attempts, self.pages = attempts, pages
        super().__init__(f"Still {pages} pages after {attempts} attempts")


@dataclass
class FitResult:
    pdf: bytes
    pages: int
    attempts: int
    resume: dict


@dataclass
class _Candidate:
    kind: str  # bullet, skills, possible
    item_id: str
    category: str
    lines: int
    score: float = 0.0
    entry_id: str = None  # bullets: the entry they belong to
    section_id: str = None  # bullets with no entry (DEL-T08): the section they sit directly under
    order: int = 0
    effective: float = 0.0

    @property
    def group(self):
        """What `decay^n` counts bullets within: the entry, or the section for a bullet with no entry (DEL-T08)."""
        return self.entry_id or self.section_id


@dataclass
class _Page:
    settings: FitSettings
    index: dict
    lines: int = 0
    sections: set = field(default_factory=set)
    entries: set = field(default_factory=set)
    items: set = field(default_factory=set)  # bullet, skill-category, and possible item IDs
    required: set = field(default_factory=set)
    included: list = field(default_factory=list)  # (candidate, effective score), in order of inclusion
    taken: dict = field(default_factory=dict)  # entry ID (or section ID, DEL-T08) -> bullets taken

    def heading_cost(self, category, entry_id=None):
        cost = 0 if category in self.sections else self.settings.section_lines
        chain = []
        while entry_id and entry_id not in self.entries and entry_id not in chain:
            chain.append(entry_id)
            entry_id = self.index["parent"].get(entry_id)
        for e in chain:
            cost += (self.settings.role_lines if self.index["entries"][e].get("fields", {}).get("topLeft")
                     else self.settings.small_heading_lines)
        return cost

    def cost(self, candidate):
        return candidate.lines + self.heading_cost(candidate.category, candidate.entry_id)

    def add(self, candidate, effective, required=False):
        self.lines += self.cost(candidate)
        self.sections.add(candidate.category)
        entry_id = candidate.entry_id
        while entry_id and entry_id not in self.entries:
            self.entries.add(entry_id)
            entry_id = self.index["parent"].get(entry_id)
        self.items.add(candidate.item_id)
        if candidate.group:
            self.taken[candidate.group] = self.taken.get(candidate.group, 0) + 1
        if required:
            self.required.add(candidate.item_id)
        else:
            self.included.append((candidate, effective))


def fit_resume(bank, ranking, *, compile_fn=None, build_fn=None, settings=None, emit_metric=None):
    """Select, render, and prune until the resume is one page (DEL-T03). Raises FitFailed."""
    if compile_fn is None:
        from compile import compile_pdf as compile_fn
    if build_fn is None:
        from sanitize import sanitize_resume
        from template import build_document

        def build_fn(resume):
            return build_document(sanitize_resume(resume))
    settings = settings or FitSettings.from_env()
    emit_metric = emit_metric or _emit_attempts_metric
    page = select(bank, ranking, settings)
    attempts, result = 0, None
    while attempts < settings.max_attempts:
        attempts += 1
        resume = to_resume(bank, page)
        result = compile_fn(build_fn(resume))
        if result.pages <= 1:
            emit_metric(attempts)
            return FitResult(result.pdf, result.pages, attempts, resume)
        if not prune_one(page):
            break
    emit_metric(attempts)
    raise FitFailed(attempts, result.pages if result else None)


def select(bank, ranking, settings):
    """The required items, then the best candidates that fit the line estimate."""
    index = _index(bank)
    page = _Page(settings, index)
    if bank.get("header"):
        page.lines += settings.header_lines
    for candidate in _required(bank, ranking, index, settings):
        page.add(candidate, candidate.score, required=True)

    likely = _likely_candidates(ranking, index, settings, page)
    while True:
        for candidate in likely:
            n = page.taken.get(candidate.group, 0) if candidate.group else 0
            candidate.effective = candidate.score * settings.decay ** n
        fitting = [c for c in likely if page.lines + page.cost(c) <= settings.line_budget]
        if not fitting:
            break
        best = max(fitting, key=lambda c: (c.effective, -c.order))
        page.add(best, best.effective)
        likely.remove(best)

    for candidate in _possible_candidates(bank, index, settings):  # DEL-016: only now
        if page.lines + page.cost(candidate) <= settings.line_budget:
            page.add(candidate, 0.0)
    return page


def prune_one(page):
    """Remove the lowest-scoring included candidate (never a required one). False if none is left."""
    if not page.included:
        return False
    lowest = min(range(len(page.included)), key=lambda i: (page.included[i][1], -i))
    candidate, _ = page.included.pop(lowest)
    page.items.discard(candidate.item_id)
    if candidate.group:
        page.taken[candidate.group] -= 1
    return True


def to_resume(bank, page):
    """The selected items in get_bank's shape, in the bank's own order."""
    keep = page.items | page.required

    def entry(e):
        bullets = [b for b in e.get("bullets", []) if b["itemId"] in keep]
        subs = [s for s in (entry(x) for x in e.get("subEntries", [])) if s]
        whole = e["itemId"] in keep  # possible-section entries are taken whole
        if not (bullets or subs or whole or e["itemId"] in page.required):
            return None
        return {**e, "bullets": e.get("bullets", []) if whole else bullets, "subEntries": subs}

    sections = {}
    for category, items in bank.get("sections", {}).items():
        for section in items:
            if category not in LIKELY + POSSIBLE + ("education",):
                continue
            entries = [x for x in (entry(e) for e in section.get("entries", [])) if x]
            bullets = [b for b in section.get("bullets", []) if b["itemId"] in keep]
            skills = [c for c in section.get("skillCategories", []) if c["itemId"] in keep]
            if entries or bullets or skills:
                sections.setdefault(category, []).append(
                    {**section, "entries": entries, "bullets": bullets, "skillCategories": skills})
    return {"docId": bank.get("docId"), "header": bank.get("header"), "sections": sections}


# --- Building the candidates ------------------------------------------------------------------

def _index(bank):
    entries, parent, owner, category_of_entry = {}, {}, {}, {}

    def walk(entry, category, parent_id=None):
        entries[entry["itemId"]] = entry
        category_of_entry[entry["itemId"]] = category
        if parent_id:
            parent[entry["itemId"]] = parent_id
        for b in entry.get("bullets", []):
            owner[b["itemId"]] = (entry["itemId"], b)
        for sub in entry.get("subEntries", []):
            walk(sub, category, entry["itemId"])

    skill_lines, section_bullets = {}, {}
    for category, sections in bank.get("sections", {}).items():
        for section in sections:
            for b in section.get("bullets", []):
                section_bullets[b["itemId"]] = (section["itemId"], category, b)
            for e in section.get("entries", []):
                walk(e, category)
            for c in section.get("skillCategories", []):
                skill_lines[c["itemId"]] = c
    return {"entries": entries, "parent": parent, "owner": owner, "category": category_of_entry,
            "skills": skill_lines, "section_bullets": section_bullets}


def _lines(text, settings):
    return max(1, math.ceil(len(text) / settings.chars_per_line))


def _bullet(bullet_id, entry_id, score, index, settings, order):
    _, bullet = index["owner"][bullet_id]
    return _Candidate("bullet", bullet_id, index["category"][entry_id], _lines(bullet["text"], settings),
                      score=score, entry_id=entry_id, order=order)


def _ranked_entries(ranking, index):
    for key, id_key in (("rankedExperiences", "roleId"), ("rankedProjects", "projectId")):
        for ranked in ranking.get(key, []):
            entry_id = ranked.get(id_key)
            if entry_id in index["entries"]:
                yield entry_id, ranked


def _section_bullet(bullet_id, score, index, settings, order):
    section_id, category, bullet = index["section_bullets"][bullet_id]
    return _Candidate("bullet", bullet_id, category, _lines(bullet["text"], settings), score=score,
                      section_id=section_id, order=order)


def _required(bank, ranking, index, settings):
    for section in bank.get("sections", {}).get("education", []):
        for e in section.get("entries", []):
            yield _Candidate("entry", e["itemId"], "education", 0, entry_id=e["itemId"])
            for b in e.get("bullets", []):
                yield _Candidate("bullet", b["itemId"], "education", _lines(b["text"], settings), entry_id=e["itemId"])
    for entry_id, ranked in _ranked_entries({"rankedExperiences": ranking.get("rankedExperiences", [])}, index):
        bullets = [b for b in ranked.get("rankedBullets", []) if index["owner"].get(b["bulletId"], (None,))[0] == entry_id]
        if bullets:
            yield _bullet(bullets[0]["bulletId"], entry_id, bullets[0]["score"], index, settings, 0)
        else:
            yield _Candidate("entry", entry_id, index["category"][entry_id], 0, entry_id=entry_id)
        return


def _likely_candidates(ranking, index, settings, page):
    candidates, order = [], 0
    for entry_id, ranked in _ranked_entries(ranking, index):
        for b in ranked.get("rankedBullets", []):
            if index["owner"].get(b["bulletId"], (None,))[0] == entry_id and b["bulletId"] not in page.required:
                order += 1
                candidates.append(_bullet(b["bulletId"], entry_id, b["score"], index, settings, order))
    for b in ranking.get("rankedSectionBullets", []):  # DEL-T08: bullets with no role or project
        found = index["section_bullets"].get(b.get("bulletId"))
        if found and found[1] in ("experience", "projects") and b["bulletId"] not in page.required:
            order += 1
            candidates.append(_section_bullet(b["bulletId"], b["score"], index, settings, order))
    for ranked in ranking.get("skills", []):
        line = index["skills"].get(ranked.get("category"))
        if line:
            order += 1
            text = line["name"]["text"] + ": " + ", ".join(s["text"] for s in line.get("skills", []))
            candidates.append(_Candidate("skills", line["itemId"], "technical_skills", _lines(text, settings),
                                         score=ranked.get("score", 0.0), order=order))
    return candidates


def _possible_candidates(bank, index, settings):
    order = 0
    for category in POSSIBLE:
        for section in bank.get("sections", {}).get(category, []):
            for b in section.get("bullets", []):
                order += 1
                yield _Candidate("possible", b["itemId"], category, _lines(b["text"], settings), order=order)
            for e in section.get("entries", []):
                order += 1
                lines = sum(_lines(b["text"], settings) for b in e.get("bullets", [])) + settings.role_lines
                yield _Candidate("possible", e["itemId"], category, lines, order=order)


def _emit_attempts_metric(attempts):
    """DEL-T03 criterion 7: an EMF metric line, which CloudWatch turns into the RenderAttempts metric."""
    print(json.dumps({"_aws": {"Timestamp": int(time.time() * 1000), "CloudWatchMetrics": [
        {"Namespace": "Froop/Delivery", "Dimensions": [[]], "Metrics": [{"Name": "RenderAttempts", "Unit": "Count"}]}]},
        "RenderAttempts": attempts}))
