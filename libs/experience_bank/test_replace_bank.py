"""EB-T05: replace the bank safely, one test group per acceptance criterion."""
import boto3
import pytest
from moto import mock_aws

from experience_bank import ExperienceBank
from experience_bank import store
from experience_bank.testing import sample_items, seed_bank
from froop_keys.testing import create_table

ALEX = "aaaaaaaa-0000-0000-0000-000000000001"
BUCKET = "froop-test-uploads"
NOW = 1_800_000_000


@pytest.fixture
def env():
    with mock_aws():
        dynamo = boto3.resource("dynamodb", region_name="us-east-1")
        table = dynamo.Table(create_table(dynamo.meta.client))
        s3 = boto3.client("s3", region_name="us-east-1")
        s3.create_bucket(Bucket=BUCKET)
        clock = {"now": NOW}
        yield ExperienceBank(table, s3, BUCKET, clock=lambda: clock["now"]), table, clock


def new_upload(bank, clock, at=None):
    """Issue an upload at `at` (default now), so issue order is under the test's control."""
    if at is not None:
        clock["now"] = at
    return bank.create_upload(ALEX)["docId"]


def bank_ids(bank):
    result = bank.get_bank(ALEX)
    ids = {s["itemId"].split(".")[0] for sections in result["sections"].values() for s in sections}
    return result["docId"], ids


# Criterion 1: a file's arrival moves the record to pending ------------------------------------------

def test_1_arrival_moves_awaiting_file_to_pending(env):
    bank, _, _ = env
    doc = bank.create_upload(ALEX)["docId"]
    assert bank.mark_file_arrived(ALEX, doc) is True
    assert bank.upload_status(ALEX, doc)["status"] == "pending"


def test_1_a_retried_event_or_unknown_upload_changes_nothing(env):
    bank, _, _ = env
    doc = bank.create_upload(ALEX)["docId"]
    bank.mark_file_arrived(ALEX, doc)
    assert bank.mark_file_arrived(ALEX, doc) is False
    assert bank.mark_file_arrived(ALEX, "unknown") is False


# Criterion 2: items, then one conditional pointer switch, then cleanup -------------------------------

def test_2_successful_parse_becomes_the_current_bank(env):
    bank, table, _ = env
    seed_bank(table, ALEX, "old", uploaded_at="2000-01-01T00:00:00.000000Z")
    doc = bank.create_upload(ALEX)["docId"]
    bank.mark_file_arrived(ALEX, doc)
    assert bank.store_bank(ALEX, doc, sample_items(doc)) is True
    assert bank_ids(bank) == (doc, {doc})
    assert bank.upload_status(ALEX, doc) == {"status": "parsed", "docId": doc, "isCurrentBank": True}
    assert {i["docId"] for i in store.all_item_keys(table, ALEX)} == {doc}  # old items deleted


def test_2_unclassified_status_and_missing_header_are_recorded(env):
    bank, _, _ = env
    doc = bank.create_upload(ALEX)["docId"]
    bank.mark_file_arrived(ALEX, doc)
    bank.store_bank(ALEX, doc, sample_items(doc), status="parsed_with_unclassified", header_missing=True)
    assert bank.upload_status(ALEX) == {"status": "parsed_with_unclassified", "docId": doc, "headerMissing": True}


def test_2_items_are_written_before_the_pointer_moves(env):
    bank, table, _ = env
    doc = bank.create_upload(ALEX)["docId"]
    bank.mark_file_arrived(ALEX, doc)
    seen = {}
    real_switch = bank._switch_pointer

    def watch(sub, doc_id, uploaded_at):
        seen["items"] = len(list(store.doc_items(table, ALEX, doc_id)))
        seen["pointer"] = bank.current_doc_id(ALEX)
        return real_switch(sub, doc_id, uploaded_at)

    bank._switch_pointer = watch
    bank.store_bank(ALEX, doc, sample_items(doc))
    assert seen == {"items": len(sample_items(doc)), "pointer": None}


def test_2_replaced_items_get_a_ttl_if_deleting_stops_partway(env, monkeypatch):
    bank, table, _ = env
    seed_bank(table, ALEX, "old", uploaded_at="2000-01-01T00:00:00.000000Z")
    doc = bank.create_upload(ALEX)["docId"]
    bank.mark_file_arrived(ALEX, doc)

    class Broken:
        def __enter__(self):
            raise RuntimeError("crashed while deleting")

        def __exit__(self, *exc):
            return False

    real = bank.clean_up_replaced

    def crash_on_delete(sub):
        monkeypatch.setattr(type(table), "batch_writer", lambda self, **kw: Broken())
        return real(sub)

    monkeypatch.setattr(bank, "clean_up_replaced", crash_on_delete)
    with pytest.raises(RuntimeError):
        bank.store_bank(ALEX, doc, sample_items(doc))
    monkeypatch.undo()
    old = [table.get_item(Key={"PK": k["PK"], "SK": k["SK"]})["Item"]
           for k in store.all_item_keys(table, ALEX) if k["docId"] == "old"]
    assert old and all(i["expiresAt"] == NOW + 86400 for i in old)
    assert bank.current_doc_id(ALEX) == doc


def test_2_a_retry_after_a_crash_finishes_the_switch(env):
    bank, table, _ = env
    doc = bank.create_upload(ALEX)["docId"]
    bank.mark_file_arrived(ALEX, doc)
    bank._switch_pointer = lambda *a: (_ for _ in ()).throw(RuntimeError("crashed before the switch"))
    with pytest.raises(RuntimeError):
        bank.store_bank(ALEX, doc, sample_items(doc))
    del bank._switch_pointer
    assert bank.current_doc_id(ALEX) is None
    assert bank.store_bank(ALEX, doc, sample_items(doc)) is True
    assert bank.store_bank(ALEX, doc, sample_items(doc)) is True  # and repeating is harmless
    assert bank_ids(bank) == (doc, {doc})


# Criterion 3: a reader sees the whole old bank or the whole new one ---------------------------------

class SwitchMidRead:
    """A table proxy: the first page of a bank read returns, then a replacement runs before page two."""

    def __init__(self, table, replace):
        self.table, self.replace, self.done = table, replace, False

    def __getattr__(self, name):
        return getattr(self.table, name)

    def query(self, **kwargs):
        if not self.done and ":ITEM#" not in str(kwargs) and "Limit" not in kwargs:
            kwargs["Limit"] = 3
            page = self.table.query(**kwargs)
            self.done = True
            self.replace()
            return page
        return self.table.query(**kwargs)


def test_3_a_read_during_a_replacement_never_mixes_banks(env):
    bank, table, _ = env
    seed_bank(table, ALEX, "old", uploaded_at="2000-01-01T00:00:00.000000Z")
    new = bank.create_upload(ALEX)["docId"]
    bank.mark_file_arrived(ALEX, new)
    proxy = SwitchMidRead(table, lambda: bank.store_bank(ALEX, new, sample_items(new)))
    reader = ExperienceBank(proxy, None, BUCKET)
    result = reader.get_bank(ALEX)
    items = [s for sections in result["sections"].values() for s in sections]
    assert result["docId"] == new and {i["itemId"].split(".")[0] for i in items} == {new}
    assert len(items) == 4 and len(result["unclassified"]) == 1  # the whole new bank


def test_3_without_a_switch_the_old_bank_reads_whole(env):
    bank, table, _ = env
    seed_bank(table, ALEX, "old")
    result = bank.get_bank(ALEX)
    assert result["docId"] == "old" and len(result["sections"]) == 4


# Criterion 4: a failed parse leaves the current bank alone -------------------------------------------

def test_4_failed_parse_records_reason_and_keeps_the_bank(env):
    bank, table, _ = env
    seed_bank(table, ALEX, "old")
    before = bank.get_bank(ALEX)
    doc = bank.create_upload(ALEX)["docId"]
    bank.mark_file_arrived(ALEX, doc)
    assert bank.mark_failed(ALEX, doc, "dangerous_command: \\input") is True
    assert bank.get_bank(ALEX) == before and bank.current_doc_id(ALEX) == "old"
    assert bank.upload_status(ALEX, doc) == {"status": "failed", "docId": doc,
                                             "reason": "dangerous_command: \\input", "isCurrentBank": False}
    assert bank.store_bank(ALEX, doc, sample_items(doc)) is False  # a failed upload never becomes current


# Criterion 5: the upload issued later wins ---------------------------------------------------------

def test_5_older_upload_finishing_last_never_becomes_current(env):
    bank, _, clock = env
    older = new_upload(bank, clock, NOW)
    newer = new_upload(bank, clock, NOW + 60)
    for doc in (older, newer):
        bank.mark_file_arrived(ALEX, doc)
    assert bank.store_bank(ALEX, newer, sample_items(newer)) is True
    assert bank.store_bank(ALEX, older, sample_items(older)) is False
    assert bank_ids(bank) == (newer, {newer})
    assert bank.upload_status(ALEX, older)["status"] == "parsed"  # parsed, but not current
    assert {i["docId"] for i in store.all_item_keys(bank.table, ALEX)} == {newer}


def test_5_in_order_finishes_end_on_the_newer_upload(env):
    bank, _, clock = env
    older = new_upload(bank, clock, NOW)
    newer = new_upload(bank, clock, NOW + 60)
    for doc in (older, newer):
        bank.mark_file_arrived(ALEX, doc)
        bank.store_bank(ALEX, doc, sample_items(doc))
    assert bank_ids(bank) == (newer, {newer})


# Criterion 6: a file after its link expired is ignored ---------------------------------------------

def test_6_late_file_is_ignored_and_stays_expired(env):
    bank, _, clock = env
    doc = bank.create_upload(ALEX)["docId"]
    clock["now"] = NOW + 901
    assert bank.mark_file_arrived(ALEX, doc) is False
    assert bank.upload_status(ALEX, doc)["status"] == "expired"
    assert bank.store_bank(ALEX, doc, sample_items(doc)) is False
    assert bank.current_doc_id(ALEX) is None


def test_6_a_file_at_the_last_second_is_accepted(env):
    bank, _, clock = env
    doc = bank.create_upload(ALEX)["docId"]
    clock["now"] = NOW + 900
    assert bank.mark_file_arrived(ALEX, doc) is True


def test_store_bank_rejects_unknown_status(env):
    bank, _, _ = env
    doc = bank.create_upload(ALEX)["docId"]
    with pytest.raises(ValueError):
        bank.store_bank(ALEX, doc, [], status="done")
