"""EB-T01: the experience bank package, one test group per acceptance criterion."""
import re
from pathlib import Path

import boto3
import pytest
from moto import mock_aws

from experience_bank import STATUSES, ExperienceBank, allowed_commands, supported_templates
from experience_bank import store
from experience_bank.testing import sample_items, seed_bank, seed_upload
from froop_keys.testing import create_table

ALEX = "aaaaaaaa-0000-0000-0000-000000000001"
BLAKE = "bbbbbbbb-0000-0000-0000-000000000002"
BUCKET = "froop-test-uploads"
NOW = 1_800_000_000
REPO = Path(__file__).resolve().parents[2]


@pytest.fixture
def env():
    with mock_aws():
        dynamo = boto3.resource("dynamodb", region_name="us-east-1")
        table = dynamo.Table(create_table(dynamo.meta.client))
        s3 = boto3.client("s3", region_name="us-east-1")
        s3.create_bucket(Bucket=BUCKET)
        clock = {"now": NOW}
        bank = ExperienceBank(table, s3, BUCKET, clock=lambda: clock["now"], pending_timeout_seconds=600)
        yield bank, table, s3, clock


# Criterion 1: the package is the only code that touches DOC# items -----------------------

def test_1_package_lives_in_libs_experience_bank():
    assert Path(store.__file__).resolve().parent == REPO / "libs" / "experience_bank"


def test_1_no_other_code_mentions_doc_keys():
    allowed = {REPO / "libs" / "experience_bank", REPO / "libs" / "froop_keys"}
    offenders = []
    for folder in ("services", "libs"):
        for path in (REPO / folder).rglob("*.py"):
            if any(parent in allowed for parent in path.parents):
                continue
            if re.search(r"[\"']DOC#|froop_keys\.doc\(|\bdoc\(", path.read_text(encoding="utf-8")):
                offenders.append(str(path.relative_to(REPO)))
    assert offenders == []


# Criterion 2: get_bank -------------------------------------------------------------------

def test_2_get_bank_groups_by_category_with_header_and_skills(env):
    bank, table, _, _ = env
    seed_bank(table, ALEX, "doc1")
    result = bank.get_bank(ALEX)
    assert result["docId"] == "doc1" and result["status"] == "parsed"
    assert result["header"]["text"] == "Alex Example alex@example.com"
    assert list(result["sections"]) == ["education", "experience", "projects", "technical_skills"]
    role = result["sections"]["experience"][0]["entries"][0]
    assert role["fields"]["topLeft"]["text"] == "Software Intern"
    assert [b["text"] for b in role["bullets"]] == ["Cut report time by 40% with Python", "Wrote tests for R&D tools"]
    assert role["subEntries"][0]["bullets"][0]["text"] == "Mentored two new interns"
    skills = result["sections"]["technical_skills"][0]["skillCategories"][0]
    assert skills["name"]["text"] == "Languages" and [s["source"] for s in skills["skills"]] == ["Python", "C/C++"]


def test_2_unclassified_items_are_marked_and_kept_apart(env):
    bank, table, _, _ = env
    seed_bank(table, ALEX, "doc1")
    result = bank.get_bank(ALEX)
    assert [u["heading"]["text"] for u in result["unclassified"]] == ["Hackathons"]
    assert all(u["unclassified"] for u in result["unclassified"])
    assert not any(s["unclassified"] for sections in result["sections"].values() for s in sections)


def test_2_only_the_current_upload_is_returned(env):
    bank, table, _, _ = env
    seed_bank(table, ALEX, "old", current=False)
    seed_bank(table, ALEX, "new")
    ids = {s["itemId"].split(".")[0] for sections in bank.get_bank(ALEX)["sections"].values() for s in sections}
    assert ids == {"new"}


def test_2_no_bank_yet(env):
    bank, _, _, _ = env
    assert bank.get_bank(ALEX) == {"docId": None, "status": "none", "header": None, "sections": {}, "unclassified": []}


def test_2_items_keep_source_and_text_and_hide_storage_keys(env):
    bank, table, _, _ = env
    seed_bank(table, ALEX, "doc1")
    bullet = bank.get_bank(ALEX)["sections"]["experience"][0]["entries"][0]["bullets"][0]
    assert bullet["source"] == r"Cut report time by 40\% with \textbf{Python}"
    assert not {"PK", "SK"} & set(bullet)


def test_2_reads_page_through_a_large_bank(env):
    bank, table, _, _ = env
    items = [{"itemType": "Section", "itemId": store.item_id("big", 1), "category": "experience", "position": 0,
              "heading": {"source": "Experience", "text": "Experience"}}]
    items += [{"itemType": "Bullet", "itemId": store.item_id("big", n), "sectionId": store.item_id("big", 1),
               "position": n, "source": "x" * 4000, "text": "x" * 4000} for n in range(2, 402)]
    seed_bank(table, ALEX, "big", items=items)
    assert len(bank.get_bank(ALEX)["sections"]["experience"][0]["bullets"]) == 400


# Criterion 3: get_items ------------------------------------------------------------------

def test_3_get_items_returns_found_and_lists_missing(env):
    bank, table, _, _ = env
    seed_bank(table, ALEX, "doc1")
    wanted = [store.item_id("doc1", 6), store.item_id("doc1", 15), store.item_id("gone", 1), "not-an-id", None]
    result = bank.get_items(ALEX, wanted)
    assert result["items"][store.item_id("doc1", 6)]["text"] == "Cut report time by 40% with Python"
    assert result["items"][store.item_id("doc1", 15)]["itemType"] == "Skill"
    assert result["missing"] == [store.item_id("gone", 1), "not-an-id", None]


# Criterion 4: delete_bank ----------------------------------------------------------------

def test_4_delete_bank_removes_items_and_files_and_is_repeatable(env):
    bank, table, s3, _ = env
    seed_bank(table, ALEX, "doc1")
    seed_bank(table, BLAKE, "docB")
    s3.put_object(Bucket=BUCKET, Key=f"uploads/{ALEX}/doc1.tex", Body=b"x")
    s3.put_object(Bucket=BUCKET, Key=f"uploads/{BLAKE}/docB.tex", Body=b"x")
    bank.delete_bank(ALEX)
    bank.delete_bank(ALEX)
    assert bank.get_bank(ALEX)["docId"] is None and bank.upload_status(ALEX)["status"] == "none"
    assert list(store.all_doc_keys(table, ALEX)) == []
    keys = [o["Key"] for o in s3.list_objects_v2(Bucket=BUCKET).get("Contents", [])]
    assert keys == [f"uploads/{BLAKE}/docB.tex"]
    assert bank.get_bank(BLAKE)["docId"] == "docB"


# Criterion 5: upload_status --------------------------------------------------------------

def test_5_none_before_any_upload(env):
    bank, _, _, _ = env
    assert bank.upload_status(ALEX) == {"status": "none", "docId": None}
    assert bank.upload_status(ALEX, "nope") == {"status": "none", "docId": "nope", "isCurrentBank": False}


@pytest.mark.parametrize("status", ["awaiting_file", "pending", "parsed", "parsed_with_unclassified"])
def test_5_reports_stored_status(env, status):
    bank, table, _, _ = env
    seed_upload(table, ALEX, "d1", status, upload_expires_at=NOW + 900, pending_since=NOW)
    assert bank.upload_status(ALEX)["status"] == status


def test_5_failed_has_a_reason(env):
    bank, table, _, _ = env
    seed_upload(table, ALEX, "d1", "failed", reason="not_latex")
    assert bank.upload_status(ALEX) == {"status": "failed", "docId": "d1", "reason": "not_latex"}


def test_5_unused_link_reports_expired(env):
    bank, table, _, clock = env
    seed_upload(table, ALEX, "d1", "awaiting_file", upload_expires_at=NOW + 900)
    clock["now"] = NOW + 901
    assert bank.upload_status(ALEX)["status"] == "expired"


def test_5_stuck_pending_reports_failed_timeout(env):
    bank, table, _, clock = env
    seed_upload(table, ALEX, "d1", "pending", pending_since=NOW)
    clock["now"] = NOW + 600
    assert bank.upload_status(ALEX)["status"] == "pending"
    clock["now"] = NOW + 601
    assert bank.upload_status(ALEX) == {"status": "failed", "docId": "d1", "reason": "timeout"}


def test_5_latest_issued_upload_and_is_current_bank(env):
    bank, table, _, _ = env
    seed_bank(table, ALEX, "first", uploaded_at="2026-12-01T10:00:00.000000Z")
    seed_upload(table, ALEX, "second", "pending", uploaded_at="2026-12-02T10:00:00.000000Z", pending_since=NOW)
    assert bank.upload_status(ALEX)["docId"] == "second"
    assert bank.upload_status(ALEX, "first")["isCurrentBank"] is True
    assert bank.upload_status(ALEX, "second")["isCurrentBank"] is False


def test_5_status_list_is_fixed():
    assert STATUSES == ("none", "awaiting_file", "pending", "parsed", "parsed_with_unclassified", "failed", "expired")


# Criterion 6: supported_templates and allowed_commands -----------------------------------------

def test_6_supported_templates_lists_jakes_macros():
    result = supported_templates()
    jake = next(t for t in result["templates"] if t["id"] == "jakes-resume")
    assert jake["macros"]["resumeSubheading"] == 4 and jake["macros"]["resumeSubSubheading"] == 2
    assert jake["macros"]["resumeSubItem"] == 1 and jake["macros"]["resumeProjectHeading"] == 2
    assert result["structure"]["sections"] == ["section", "section*"]


def test_6_allowed_commands_are_eb_023_rules_3_to_7():
    result = allowed_commands()
    assert {"textbf", "underline", "mbox"} <= set(result["formatting"])
    assert {"vspace", "Huge", "scshape", "\\"} <= set(result["layout"])
    assert result["escapes"]["&"] == "&" and result["escapes"]["textbackslash"] == "\\"
    assert result["math"] == {"sim": "~", "cdot": "\u00b7", "bullet": "\u2022"}
    assert "href" not in result["formatting"]  # links are rule 2, not part of this list


def test_6_callers_get_copies():
    supported_templates()["templates"].clear()
    allowed_commands()["formatting"].clear()
    assert supported_templates()["templates"] and allowed_commands()["formatting"]


# Criterion 7: every function is scoped to its student -------------------------------------

def test_7_another_students_data_is_never_returned(env):
    bank, table, _, _ = env
    seed_bank(table, BLAKE, "docB")
    assert bank.get_bank(ALEX)["docId"] is None
    assert bank.get_items(ALEX, [store.item_id("docB", 6)]) == {"items": {}, "missing": [store.item_id("docB", 6)]}
    assert bank.upload_status(ALEX, "docB")["status"] == "none"


@pytest.mark.parametrize("bad", ["", "USER#x", "a#b", None])
def test_7_malformed_sub_is_rejected(env, bad):
    bank, _, _, _ = env
    with pytest.raises(ValueError):
        bank.get_bank(bad)


def test_sample_items_are_registered_types():
    assert {i["itemType"] for i in sample_items("d")} <= set(store.ITEM_TYPES)


# Interface fixture (root AGENTS.md): consumers code against contracts/get_bank.example.json -----

def test_contract_example_matches_real_output(env):
    import json
    bank, table, _, _ = env
    seed_bank(table, ALEX, "doc1")
    example = json.loads((Path(__file__).parent / "contracts" / "get_bank.example.json").read_text(encoding="utf-8"))
    assert bank.get_bank(ALEX) == example


def test_current_document_condition_rejects_replaced_and_deleted_bank(env):
    bank, table, _, _ = env
    client = boto3.client("dynamodb", region_name="us-east-1")
    seed_bank(table, ALEX, "old")
    def check(doc_id):
        client.transact_write_items(TransactItems=[{"ConditionCheck": bank.current_document_condition(ALEX, doc_id)}])
    check("old")
    seed_bank(table, ALEX, "new")
    with pytest.raises(client.exceptions.TransactionCanceledException) as replaced:
        check("old")
    assert replaced.value.response["CancellationReasons"][0]["Code"] == "ConditionalCheckFailed"
    check("new")
    bank.delete_bank(ALEX)
    with pytest.raises(client.exceptions.TransactionCanceledException) as deleted:
        check("new")
    assert deleted.value.response["CancellationReasons"][0]["Code"] == "ConditionalCheckFailed"
