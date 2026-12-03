"""Interface fixtures for delivery: the bank each EB-T08 sample produces (root AGENTS.md rules).

`libs/experience_bank/contracts/banks/{name}.json` is exactly what get_bank returns
after the sample is parsed and banked. Delivery's tests (DEL-T03 calibration) use
these instead of importing the parser. This test fails if any fixture drifts;
regenerate with:  FROOP_WRITE_FIXTURES=1 python scripts/run_tests.py services/parser
"""
import json
import os
from pathlib import Path

import boto3
import pytest
from moto import mock_aws

from bank_items import to_bank_items
from experience_bank import ExperienceBank, sample_files
from experience_bank.testing import seed_upload
from froop_keys.testing import create_table
from reader import read_upload
from structure import parse_resume

FIXTURES = Path(sample_files.SAMPLES_DIR).parent / "contracts" / "banks"
ALEX = "aaaaaaaa-0000-0000-0000-000000000001"
PARSEABLE = [n for n in sample_files.names() if sample_files.expected(n)["outcome"] != "failed"]


def bank_for(name):
    with mock_aws():
        dynamo = boto3.resource("dynamodb", region_name="us-east-1")
        table = dynamo.Table(create_table(dynamo.meta.client))
        s3 = boto3.client("s3", region_name="us-east-1")
        s3.create_bucket(Bucket="froop-test-uploads")
        bank = ExperienceBank(table, s3, "froop-test-uploads", clock=lambda: 1_800_000_000)
        doc = f"sample-{name.replace('_', '-')}"  # fixed, so the fixtures' item IDs are stable
        seed_upload(table, ALEX, doc, "pending", uploaded_at="2027-01-15T08:00:00.000000Z",
                    upload_expires_at=1_800_000_900, pending_since=1_800_000_000)
        resume = parse_resume(read_upload(sample_files.read(name)))
        bank.store_bank(ALEX, doc, to_bank_items(resume, doc),
                        status="parsed_with_unclassified" if resume.leftovers else "parsed",
                        header_missing=resume.header_missing)
        return bank.get_bank(ALEX)


@pytest.mark.parametrize("name", PARSEABLE)
def test_bank_fixture_matches_the_parser(name):
    path = FIXTURES / f"{name}.json"
    current = bank_for(name)
    if os.environ.get("FROOP_WRITE_FIXTURES") == "1":
        FIXTURES.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(current, indent=1, ensure_ascii=False) + "\n", encoding="utf-8", newline="\n")
    assert json.loads(path.read_text(encoding="utf-8")) == current
