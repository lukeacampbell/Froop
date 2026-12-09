"""JDM-T06 criterion 6: the versioned sample set and the harness that judges a ranker on it."""
import json
from pathlib import Path

import pytest

import ranking_quality as rq
from bank_ranking import candidates
from lexical_ranking import lexical_rank

ROOT = Path(__file__).resolve().parents[2]
DATA = rq.load()
ROWS = candidates(json.loads((ROOT / DATA["bank"]).read_text(encoding="utf-8")))


def test_jdm_t06_criterion_6_the_set_is_versioned_and_has_every_kind():
    assert DATA["version"] == "ranking-samples-v1"
    kinds = [s["kind"] for s in DATA["samples"]]
    assert set(kinds) == set(rq.KINDS) and all(kinds.count(k) >= 2 for k in rq.KINDS)
    assert len({s["id"] for s in DATA["samples"]}) == len(DATA["samples"])


def test_jdm_t06_criterion_6_expectations_name_real_bank_items():
    for sample in DATA["samples"]:
        for field, kind in (("expectTopRole", "role"), ("trap", "role"), ("expectTopBullet", "bullet")):
            if field in sample:
                assert ROWS[sample[field]]["kind"] == kind, (sample["id"], field)
        if sample["kind"] == "misleading":
            assert sample["trap"] != sample["expectTopRole"]
        if sample["kind"] == "unrelated":
            assert "expectTopRole" not in sample


def test_jdm_t06_criterion_6_the_samples_are_synthetic():
    text = json.dumps(DATA["samples"]).lower()
    assert "http" not in text and "@" not in text


def test_jdm_t06_criterion_6_lexical_baseline_on_the_set():
    report = rq.evaluate(lexical_rank, DATA["samples"], ROWS)
    assert report == {"relevant": {"total": 4, "hits": 4}, "unrelated": {"total": 2, "valid": 2},
                      "misleading": {"total": 2, "hits": 2, "fooled": 0}}


def test_jdm_t06_criterion_6_a_ranker_that_follows_words_only_is_caught_by_the_traps():
    def trap_ranker(post, rows):  # always puts the software role first, as naive overlap would
        return {"rankedExperiences": [{"roleId": "sample-clean.0005", "rankedBullets": [
            {"bulletId": "sample-clean.0007"}]}]}
    report = rq.evaluate(trap_ranker, DATA["samples"], ROWS)
    assert report["misleading"] == {"total": 2, "hits": 0, "fooled": 2}
    assert report["relevant"]["hits"] == 2  # the teaching and the report-speed samples miss


@pytest.mark.parametrize("sample", [s for s in DATA["samples"] if s["kind"] != "unrelated"], ids=lambda s: s["id"])
def test_jdm_t06_criterion_6_every_ranking_is_valid_for_each_sample(sample):
    ranking = lexical_rank({"title": sample["title"], "description": sample["description"]}, ROWS)
    assert {r["roleId"] for r in ranking["rankedExperiences"]} <= {i for i, r in ROWS.items() if r["kind"] == "role"}
