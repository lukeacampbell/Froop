"""EB-T05: every EB-T08 sample, parsed and banked, reads back as its expected output."""
import boto3
import pytest
from moto import mock_aws

from bank_items import to_bank_items
from experience_bank import ExperienceBank, sample_files
from froop_keys.testing import create_table
from reader import read_upload
from structure import parse_resume

ALEX = "aaaaaaaa-0000-0000-0000-000000000001"
PARSEABLE = [n for n in sample_files.names() if sample_files.expected(n)["outcome"] != "failed"]


def from_bank(bank):
    """get_bank's result in the expected-output shape, sections grouped by category."""
    def entry(e):
        return {"entryType": e["entryType"], "fields": {k: v["text"] for k, v in e["fields"].items()},
                "bullets": [b["text"] for b in e["bullets"]], "subEntries": [entry(s) for s in e["subEntries"]]}

    return {category: [{"heading": s["heading"]["text"], "entries": [entry(e) for e in s["entries"]],
                        "bullets": [b["text"] for b in s["bullets"]],
                        "skillCategories": [{"name": c["name"]["text"], "skills": [k["text"] for k in c["skills"]]}
                                            for c in s["skillCategories"]]}
                        for s in sections]
            for category, sections in bank["sections"].items()}


def by_category(expected):
    grouped = {}
    for s in expected["sections"]:
        grouped.setdefault(s["category"], []).append({k: v for k, v in s.items() if k != "category"})
    return grouped


@pytest.mark.parametrize("name", PARSEABLE)
def test_parsed_sample_reads_back_from_the_bank(name):
    with mock_aws():
        dynamo = boto3.resource("dynamodb", region_name="us-east-1")
        table = dynamo.Table(create_table(dynamo.meta.client))
        s3 = boto3.client("s3", region_name="us-east-1")
        s3.create_bucket(Bucket="froop-test-uploads")
        bank = ExperienceBank(table, s3, "froop-test-uploads")
        doc = bank.create_upload(ALEX)["docId"]
        bank.mark_file_arrived(ALEX, doc)
        resume = parse_resume(read_upload(sample_files.read(name)))
        status = "parsed_with_unclassified" if resume.leftovers else "parsed"
        assert bank.store_bank(ALEX, doc, to_bank_items(resume, doc), status=status,
                               header_missing=resume.header_missing)
        result = bank.get_bank(ALEX)

    expected = sample_files.expected(name)
    assert from_bank(result) == by_category(expected)
    assert (result["header"] or {}).get("text") == (expected["header"] or {}).get("text")
    assert [u["heading"]["text"] for u in result["unclassified"]] == [x["heading"] for x in expected["leftovers"]]
    assert result["status"] == status


def test_item_ids_are_unique_and_name_their_upload():
    resume = parse_resume(read_upload(sample_files.read("clean")))
    items = to_bank_items(resume, "doc9")
    ids = [i["itemId"] for i in items]
    assert len(ids) == len(set(ids)) and all(i.startswith("doc9.") for i in ids)
