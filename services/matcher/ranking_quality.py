"""JDM-T06 criterion 6: judge a ranker on the versioned sample set before choosing a model.

`evaluate(rank, samples, rows)` runs any ranker with the Matcher's signature
(`rank(post, rows) -> validated JDM-005 ranking`) over the samples and reports, in counts only:
- relevant: how often the expected role (and bullet, when named) comes first;
- misleading: how often the expected role comes first, and how often the trap does;
- unrelated: that every ranking is still valid (nothing is filtered or invented).
No precision target is assumed: the report is for comparing rankers, such as `lexical_v1` and a
Bedrock model, on the same set.
"""
import json
from pathlib import Path

SAMPLES = Path(__file__).resolve().parent / "fixtures" / "ranking_samples" / "v1.json"
KINDS = ("relevant", "unrelated", "misleading")


def load(path=SAMPLES):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def _top(ranking):
    roles = ranking.get("rankedExperiences") or []
    if not roles:
        return None, None
    first = roles[0]
    bullets = first.get("rankedBullets") or []
    return first["roleId"], bullets[0]["bulletId"] if bullets else None


def evaluate(rank, samples, rows):
    report = {kind: {"total": 0} for kind in KINDS}
    report["relevant"]["hits"] = 0
    report["misleading"].update(hits=0, fooled=0)
    report["unrelated"]["valid"] = 0
    for sample in samples:
        kind = sample["kind"]
        ranking = rank({"title": sample["title"], "description": sample["description"]}, rows)
        role, bullet = _top(ranking)
        counts = report[kind]
        counts["total"] += 1
        if kind == "unrelated":
            counts["valid"] += bool(ranking.get("rankedExperiences") is not None)
            continue
        hit = role == sample["expectTopRole"] and (
            "expectTopBullet" not in sample or bullet == sample["expectTopBullet"])
        counts["hits"] += hit
        if kind == "misleading":
            counts["fooled"] += role == sample["trap"]
    return report
