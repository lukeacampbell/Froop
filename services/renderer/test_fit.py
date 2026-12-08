"""DEL-T03: fit the resume to one page, one test group per acceptance criterion.

Banks come from experience-bank's interface fixtures (contracts/banks). Criterion 6
compiles for real, so it runs in the Renderer image (see test_compile.py).
"""
import json
import shutil
from dataclasses import replace
from pathlib import Path

import pytest

from experience_bank import sample_files
from fit import FitFailed, FitSettings, fit_resume, prune_one, select, to_resume

BANKS = Path(sample_files.SAMPLES_DIR).parent / "contracts" / "banks"
SETTINGS = FitSettings()


def bank(name):
    return json.loads((BANKS / f"{name}.json").read_text(encoding="utf-8"))


def ranking_for(b):
    """A ranking in the JDM-I03 shape: everything, best first in bank order."""
    score = iter(x / 1000 for x in range(999, 0, -1))
    ranked = {"rankedExperiences": [], "rankedProjects": [], "skills": []}

    def entries(category, key, id_key):
        for section in b["sections"].get(category, []):
            for e in section["entries"]:
                for x in [e] + e.get("subEntries", []):
                    ranked[key].append({id_key: x["itemId"], "score": next(score),
                                        "rankedBullets": [{"bulletId": y["itemId"], "score": next(score)}
                                                          for y in x["bullets"]]})

    entries("experience", "rankedExperiences", "roleId")
    entries("projects", "rankedProjects", "projectId")
    for section in b["sections"].get("technical_skills", []):
        for c in section["skillCategories"]:
            ranked["skills"].append({"category": c["itemId"], "score": next(score),
                                     "rankedSkills": [s["itemId"] for s in c["skills"]]})
    return ranked


def texts(resume):
    found = []
    for sections in resume["sections"].values():
        for s in sections:
            for e in s["entries"]:
                found += [b["text"] for b in e["bullets"]]
                for sub in e["subEntries"]:
                    found += [b["text"] for b in sub["bullets"]]
            found += [b["text"] for b in s["bullets"]]
    return found


# Criterion 1: required items are always included ----------------------------------------------------

def test_1_required_items_survive_a_tiny_page():
    b = bank("clean")
    page = select(b, ranking_for(b), replace(SETTINGS, line_budget=1))
    resume = to_resume(b, page)
    assert resume["header"] == b["header"]
    assert len(resume["sections"]["education"][0]["entries"]) == len(b["sections"]["education"][0]["entries"])
    role = resume["sections"]["experience"][0]["entries"]
    assert len(role) == 1 and [x["text"] for x in role[0]["bullets"]] == [
        "Cut report generation time by 40% by caching SQL queries"]
    assert set(resume["sections"]) == {"education", "experience"}


def test_1_required_items_are_never_pruned():
    b = bank("clean")
    page = select(b, ranking_for(b), SETTINGS)
    while prune_one(page):
        pass
    resume = to_resume(b, page)
    assert resume["header"] and resume["sections"]["education"] and resume["sections"]["experience"]


# Criterion 2: the candidate pool ---------------------------------------------------------------------

def test_2_leadership_and_unlisted_sections_never_go_in():
    b = bank("clean")
    resume = to_resume(b, select(b, ranking_for(b), replace(SETTINGS, line_budget=10_000)))
    assert "leadership" not in resume["sections"] and "Organized monthly workshops for 50 members" not in texts(resume)
    assert {"awards", "certifications", "publications"} <= set(resume["sections"])


def test_2_possible_sections_come_only_after_likely_ones():
    b = bank("clean")
    page = select(b, ranking_for(b), replace(SETTINGS, line_budget=10_000))
    kinds = [c.kind for c, _ in page.included]
    assert "possible" in kinds and kinds.index("possible") > max(i for i, k in enumerate(kinds) if k != "possible")


def test_2_possible_sections_are_left_out_when_likely_ones_fill_the_page():
    b = bank("long")
    resume = to_resume(b, select(b, ranking_for(b), SETTINGS))
    assert not {"awards", "certifications", "publications"} & set(resume["sections"])


# Criterion 3: effective score = score x decay^n ------------------------------------------------------

def test_3_decay_lets_another_entry_win_before_a_third_bullet():
    b = bank("clean")
    roles = b["sections"]["experience"][0]["entries"]
    a, c = roles[0], roles[1]
    ranking = {"rankedExperiences": [
        {"roleId": a["itemId"], "score": 1, "rankedBullets": [{"bulletId": a["bullets"][0]["itemId"], "score": 0.9},
                                                            {"bulletId": a["bullets"][1]["itemId"], "score": 0.85}]},
        {"roleId": c["itemId"], "score": 0.5, "rankedBullets": [{"bulletId": c["bullets"][0]["itemId"], "score": 0.8}]}]}
    page = select(b, ranking, replace(SETTINGS, line_budget=10_000))
    bullets = [(cand.item_id, eff) for cand, eff in page.included if cand.kind == "bullet"]
    assert [i for i, _ in bullets] == [c["bullets"][0]["itemId"], a["bullets"][1]["itemId"]]
    assert bullets[1][1] == pytest.approx(0.85 * 0.85)  # one bullet already taken from that role


def test_3_decay_is_a_setting(monkeypatch):
    monkeypatch.setenv("FIT_DECAY", "0.5")
    monkeypatch.setenv("FIT_LINE_BUDGET", "40")
    assert FitSettings.from_env().decay == 0.5 and FitSettings.from_env().line_budget == 40


def test_3_no_cap_on_bullets_per_entry():
    b = bank("long")
    resume = to_resume(b, select(b, ranking_for(b), replace(SETTINGS, line_budget=10_000)))
    assert len(resume["sections"]["experience"][0]["entries"][0]["bullets"]) == 6


# Criterion 4: fill until the estimate is full ----------------------------------------------------------

def test_4_fill_stays_within_the_line_budget():
    b = bank("long")
    for budget in (20, 40, 58):
        page = select(b, ranking_for(b), replace(SETTINGS, line_budget=budget))
        assert page.lines <= budget


def test_4_a_heading_is_paid_for_once():
    b = bank("clean")
    page = select(b, ranking_for(b), replace(SETTINGS, line_budget=10_000))
    role_bullets = [c for c, _ in page.included if c.kind == "bullet"]
    assert page.cost(role_bullets[0]) == role_bullets[0].lines  # its role and section are already on the page


# Criterion 5: render, then prune ---------------------------------------------------------------------

def fake_compile(max_bullets):
    class Pdf:
        def __init__(self, pages):
            self.pdf, self.pages = b"%PDF", pages
    return lambda resume: Pdf(1 if len(texts(resume)) <= max_bullets else 2)


def test_5_prunes_the_lowest_score_until_it_fits():
    b = bank("long")
    result = fit_resume(b, ranking_for(b), compile_fn=fake_compile(30), build_fn=lambda r: r,
                        settings=replace(SETTINGS, line_budget=10_000, max_attempts=50), emit_metric=lambda n: None)
    assert result.pages == 1 and len(texts(result.resume)) == 30
    assert result.attempts == len(texts(to_resume(b, select(b, ranking_for(b), replace(SETTINGS, line_budget=10_000))))) - 30 + 1


def test_5_gives_up_after_five_attempts():
    b = bank("long")
    seen = []
    with pytest.raises(FitFailed) as err:
        fit_resume(b, ranking_for(b), compile_fn=fake_compile(0), build_fn=lambda r: seen.append(r) or r,
                   settings=SETTINGS, emit_metric=lambda n: None)
    assert err.value.attempts == 5 and len(seen) == 5


def test_5_a_role_with_no_bullets_left_is_removed():
    b = bank("clean")
    roles = b["sections"]["experience"][0]["entries"]
    page = select(b, ranking_for(b), replace(SETTINGS, line_budget=10_000))
    while any(c.entry_id == roles[1]["itemId"] for c, _ in page.included):
        prune_one(page)
    kept = [e["itemId"] for e in to_resume(b, page)["sections"]["experience"][0]["entries"]]
    assert roles[1]["itemId"] not in kept and roles[0]["itemId"] in kept


# Criterion 6: calibration against the sample banks (needs TeX) ------------------------------------------

@pytest.mark.skipif(shutil.which("pdflatex") is None, reason="pdflatex isn't installed (runs in the image)")
@pytest.mark.parametrize("name", sorted(p.stem for p in BANKS.glob("*.json")))
def test_6_every_sample_bank_fits_one_page(name):
    b = bank(name)
    attempts = []
    result = fit_resume(b, ranking_for(b), emit_metric=attempts.append)
    assert result.pages == 1 and result.attempts == 1, (name, result.attempts)  # the estimate alone fits


# Criterion 7: a metric records the attempts ---------------------------------------------------------------

def test_7_attempts_are_emitted_as_an_emf_metric(capsys):
    b = bank("clean")
    fit_resume(b, ranking_for(b), compile_fn=fake_compile(100), build_fn=lambda r: r, settings=SETTINGS)
    line = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    assert line["RenderAttempts"] == 1
    assert line["_aws"]["CloudWatchMetrics"][0]["Metrics"][0]["Name"] == "RenderAttempts"


def test_7_attempts_are_emitted_on_failure_too():
    b = bank("long")
    counts = []
    with pytest.raises(FitFailed):
        fit_resume(b, ranking_for(b), compile_fn=fake_compile(0), build_fn=lambda r: r, settings=SETTINGS,
                   emit_metric=counts.append)
    assert counts == [5]


# DEL-T08: bullets with no role or project (rankedSectionBullets, DEL-Q17) ----------------------------------

def with_section_bullets(b, ranking=None):
    """`ranking` (or an empty one) plus every experience and projects section bullet, best first."""
    ranking = dict(ranking or {"rankedExperiences": [], "rankedProjects": [], "skills": []})
    score = iter(x / 1000 for x in range(500, 0, -1))
    ranking["rankedSectionBullets"] = [
        {"bulletId": x["itemId"], "score": next(score)}
        for category in ("experience", "projects") for s in b["sections"].get(category, []) for x in s["bullets"]]
    return ranking


def test_8_1_section_bullets_are_candidates_with_no_entry_heading():
    b = bank("other_template")
    ranking = with_section_bullets(b)
    page = select(b, ranking, replace(SETTINGS, line_budget=10_000))
    assert sorted(c.item_id for c, _ in page.included) == sorted(x["bulletId"] for x in ranking["rankedSectionBullets"])
    first = page.included[0][0]
    assert first.entry_id is None and page.lines == SETTINGS.header_lines + 3 * 1 + 2 * 2  # three bullets, two sections
    resume = to_resume(b, page)
    experience = resume["sections"]["experience"][0]
    assert experience["entries"] == [] and [x["text"] for x in experience["bullets"]] == [
        "Automated weekly reports with Python scripts at Placeholder Corp", "Reviewed pull requests for a team of four"]
    assert [x["text"] for x in resume["sections"]["projects"][0]["bullets"]] == [
        "Built a command-line budget tracker in Go"]


def test_8_1_decay_counts_bullets_taken_from_the_same_section():
    b = bank("other_template")
    e1, e2 = (x["itemId"] for x in b["sections"]["experience"][0]["bullets"])
    p1 = b["sections"]["projects"][0]["bullets"][0]["itemId"]
    ranking = {"rankedSectionBullets": [{"bulletId": e1, "score": 0.9}, {"bulletId": e2, "score": 0.85},
                                        {"bulletId": p1, "score": 0.8}]}
    page = select(b, ranking, replace(SETTINGS, line_budget=10_000))
    assert [(c.item_id, e) for c, e in page.included] == [
        (e1, pytest.approx(0.9)), (p1, pytest.approx(0.8)), (e2, pytest.approx(0.85 * 0.85))]  # 0.7225 < 0.8
    assert page.taken == {b["sections"]["experience"][0]["itemId"]: 2, b["sections"]["projects"][0]["itemId"]: 1}
    prune_one(page)  # the lowest, e2
    assert page.taken[b["sections"]["experience"][0]["itemId"]] == 1


def test_8_2_a_payload_without_the_field_is_unchanged():
    b = bank("clean")
    ranking = ranking_for(b)
    a = select(b, ranking, SETTINGS)
    c = select(b, {**ranking, "rankedSectionBullets": []}, SETTINGS)
    assert [x.item_id for x, _ in a.included] == [x.item_id for x, _ in c.included] and a.lines == c.lines
    other = bank("other_template")
    resume = to_resume(other, select(other, {"rankedExperiences": [], "rankedProjects": [], "skills": []}, SETTINGS))
    assert set(resume["sections"]) == set()  # as before: section-only bullets never reach the page


def test_8_ignores_ids_that_are_not_section_bullets():
    b = bank("clean")
    role_bullet = b["sections"]["experience"][0]["entries"][0]["bullets"][0]["itemId"]
    page = select(b, {"rankedSectionBullets": [{"bulletId": role_bullet, "score": 1}, {"bulletId": "nope", "score": 1}]},
                  SETTINGS)
    assert [c for c, _ in page.included if c.kind == "bullet"] == []


# Criteria 4 and 5 need TeX: they run in the Renderer image (CI's "Renderer TeX tests").

@pytest.mark.skipif(shutil.which("pdflatex") is None, reason="pdflatex isn't installed (runs in the image)")
def test_8_4_other_template_renders_one_page_with_its_section_bullets():
    b = bank("other_template")
    result = fit_resume(b, with_section_bullets(b), emit_metric=lambda n: None)
    assert result.pages == 1
    included = texts(result.resume)
    assert len(included) == 3 and "Reviewed pull requests for a team of four" in included


@pytest.mark.skipif(shutil.which("pdflatex") is None, reason="pdflatex isn't installed (runs in the image)")
@pytest.mark.parametrize("name", sorted(p.stem for p in BANKS.glob("*.json")))
def test_8_5_every_sample_still_fits_one_page_with_section_bullets(name):
    b = bank(name)
    result = fit_resume(b, with_section_bullets(b, ranking_for(b)), emit_metric=lambda n: None)
    assert result.pages == 1, name
