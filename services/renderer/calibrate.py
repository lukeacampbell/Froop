"""DEL-T03 criterion 6: a calibration report, run in the Renderer image.

For each line budget, how many bullets the estimate selects from the long sample,
and how many pages the first render produces. The largest budget whose first
render is still one page is the calibrated FIT_LINE_BUDGET.
  docker run --rm -v "$PWD:/repo" -w /repo/services/renderer --entrypoint sh froop-renderer -c \
    "PYTHONPATH=/repo/libs python calibrate.py"
"""
import json
from dataclasses import replace
from pathlib import Path

from compile import compile_pdf
from experience_bank import sample_files
from fit import FitSettings, select, to_resume
from sanitize import sanitize_resume
from template import build_document

BANKS = Path(sample_files.SAMPLES_DIR).parent / "contracts" / "banks"


def ranking_for(b):
    from test_fit import ranking_for as rank
    return rank(b)


def main():
    long_bank = json.loads((BANKS / "long.json").read_text(encoding="utf-8"))
    for budget in range(54, 80, 2):
        settings = replace(FitSettings(), line_budget=budget)
        resume = to_resume(long_bank, select(long_bank, ranking_for(long_bank), settings))
        bullets = sum(len(e["bullets"]) for s in resume["sections"].get("experience", []) for e in s["entries"])
        pages = compile_pdf(build_document(sanitize_resume(resume))).pages
        print(f"budget {budget}: {bullets} experience bullets, first render {pages} page(s)")


if __name__ == "__main__":
    main()
