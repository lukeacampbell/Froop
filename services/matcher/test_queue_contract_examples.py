"""Validate the discovery, match-reference and regeneration examples published for other services."""
import json
from pathlib import Path

from froop_keys import JOBICY_SOURCE_ID, check_item, match_regeneration_work_id, work

CONTRACTS = Path(__file__).parent / "contracts"


def test_queue_and_work_examples_agree():
    def sample(name):
        return json.loads((CONTRACTS / name).read_text(encoding="utf-8"))

    assert sample("discovery_message.json") == {"schemaVersion": 1, "sourceId": JOBICY_SOURCE_ID}
    ref = sample("match_reference.json")
    row = sample("pending_regeneration.json")
    work_id = match_regeneration_work_id(row["requestId"], row["postingKey"])
    assert ref == {"schemaVersion": 1, "sub": "sample-student", "workId": work_id}
    assert row["workId"] == work_id
    assert work(ref["sub"], work_id).items() <= row.items()
    assert check_item(row) == row
    assert (row["state"], row["workType"], row["generation"]) == ("pending", "per_match_regenerate", 2)
