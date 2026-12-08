"""DEL-I01 interface fixture: contracts/ must agree with handler.pdf_key."""
import importlib.util
import json
from pathlib import Path

import pytest

from handler import pdf_key

_DIR = Path(__file__).parent / "contracts"
_spec = importlib.util.spec_from_file_location("del_i01", _DIR / "del_i01.py")
del_i01 = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(del_i01)
FIXTURE = json.loads((_DIR / "del_i01_keys.json").read_text(encoding="utf-8"))
CASES = FIXTURE["cases"]


@pytest.mark.parametrize("case", CASES, ids=lambda c: f"g{c['generation']}")
def test_samples_match_the_renderer(case):
    assert pdf_key(case["sub"], case["postingKey"], case["generation"]) == case["key"]
    assert del_i01.build_key(case["sub"], case["postingKey"], case["generation"]) == case["key"]


@pytest.mark.parametrize("case", CASES, ids=lambda c: f"g{c['generation']}")
def test_parse_key_round_trips(case):
    assert del_i01.parse_key(case["key"]) == (case["sub"], case["postingKey"], case["generation"])


def test_fixture_covers_first_and_later_generations():
    assert 1 in {c["generation"] for c in CASES} and any(c["generation"] > 1 for c in CASES)


@pytest.mark.parametrize("key", FIXTURE["malformedKeys"])
def test_malformed_keys_are_rejected(key):
    with pytest.raises(ValueError):
        del_i01.parse_key(key)


@pytest.mark.parametrize("args", [("a/b", "jobicy.1", 1), ("alex", "jobicy/1", 1), ("alex", "jobicy.1", 0),
                                  ("alex", "jobicy.1", True), ("", "jobicy.1", 1), ("alex", "", 1)])
def test_build_key_rejects_bad_parts(args):
    with pytest.raises(ValueError):
        del_i01.build_key(*args)
