"""DB-T03: access-pattern tests against moto, using the shared table (DB-T01 criterion 7).

Every pattern in DB-T03 criterion 1 is covered here. DB-AP02 and AP03 go through
libs/experience_bank (EB-010 reserves the DOC# items to it). The recovery checkpoint
(DB-AP25 and AP26, DB-I04 amendment D) is tested below too.
"""
from datetime import datetime, timezone

import json
import uuid

import boto3
import pytest
from boto3.dynamodb.conditions import Attr, Key
from botocore.exceptions import ClientError
from moto import mock_aws

import froop_keys as k
from experience_bank import ExperienceBank, store
from experience_bank.testing import sample_items, seed_bank
from froop_keys.testing import create_table

ALICE = "aaaaaaaa-0000-0000-0000-000000000001"
BOB = "bbbbbbbb-0000-0000-0000-000000000002"
FEED = k.JOBICY_SOURCE_ID


@pytest.fixture
def table():
    with mock_aws():
        resource = boto3.resource("dynamodb", region_name="us-east-1")
        name = create_table(resource.meta.client)
        yield resource.Table(name)


def put(table, item, **kwargs):
    table.put_item(Item=k.check_item(item), **kwargs)


def put_new(table, item):
    put(table, item, ConditionExpression="attribute_not_exists(PK)")


def new_match(sub, posting_key, created_at, mode=None):
    item = {**k.match(sub, posting_key), "itemType": "Match", "postingKey": posting_key, "createdAt": created_at,
            **k.match_feed_gsi3(sub, created_at, posting_key)}
    if mode:
        now = datetime.fromisoformat(created_at.replace("Z", "+00:00"))
        item.update(k.digest_mark_gsi2(mode, now, sub, created_at, posting_key))
    return item


def test_ap01_profile_and_settings(table):
    put(table, {**k.profile(ALICE), "itemType": "Profile", "email": "a@example.edu"})
    put(table, {**k.settings(ALICE), "itemType": "Settings", "deliveryMode": "daily"})
    table.update_item(Key=k.settings(ALICE), UpdateExpression="SET deliveryMode = :m",
                      ExpressionAttributeValues={":m": "instant"})
    assert table.get_item(Key=k.settings(ALICE))["Item"]["deliveryMode"] == "instant"
    assert table.get_item(Key=k.profile(ALICE))["Item"]["email"] == "a@example.edu"


def test_ap04_and_criterion_3_a_posting_is_added_only_once(table):
    posting = {**k.posting("jobicy.1"), "itemType": "Posting", "title": "Intern",
               **k.recent_postings_gsi1(FEED, "2026-12-01T10:00:00Z", "jobicy.1")}
    put_new(table, posting)
    with pytest.raises(ClientError) as err:
        put_new(table, {**posting, "title": "changed"})
    assert err.value.response["Error"]["Code"] == "ConditionalCheckFailedException"
    assert table.get_item(Key=k.posting("jobicy.1"))["Item"]["title"] == "Intern"


def test_ap05_and_ap09_subscribers_of_a_source(table):
    for sub in (ALICE, BOB):
        put(table, {**k.subscription(sub, FEED), "itemType": "Subscription", "sourceId": FEED})
    table.delete_item(Key={key: k.subscription(BOB, FEED)[key] for key in ("PK", "SK")})
    rows = table.query(IndexName="GSI1", KeyConditionExpression=Key("GSI1PK").eq(k.subscribers_gsi1pk(FEED)))["Items"]
    assert [r["GSI1SK"] for r in rows] == [k.user_pk(ALICE)]


def test_ap06_catalog_sources(table):
    put(table, {**k.source_meta(FEED), "itemType": "Source", "provider": "jobicy", "visibility": "catalog"})
    rows = table.query(IndexName="GSI1", KeyConditionExpression=Key("GSI1PK").eq(k.CATALOG))["Items"]
    assert [r["PK"] for r in rows] == [k.source_pk(FEED)]


def test_ap07_and_criterion_3_one_match_per_student_and_posting(table):
    put_new(table, new_match(ALICE, "jobicy.1", "2026-12-01T10:00:00Z"))
    with pytest.raises(ClientError):
        put_new(table, new_match(ALICE, "jobicy.1", "2026-12-01T11:00:00Z"))
    put_new(table, new_match(BOB, "jobicy.1", "2026-12-01T10:00:00Z"))  # another student is fine


def test_ap08_matches_newest_first(table):
    for key, created in [("jobicy.1", "2026-12-01T10:00:00Z"), ("jobicy.2", "2026-12-02T10:00:00Z")]:
        display = {"title": key + " Engineer", "company": "Example", "location": "Remote"}
        put_new(table, {**new_match(ALICE, key, created), **display, "postingSnapshot": {**display, "description": "full"}})
    rows = table.query(IndexName="GSI3", KeyConditionExpression=Key("GSI3PK").eq(k.matches_gsi3pk(ALICE)),
                       ScanIndexForward=False)["Items"]
    # GSI3 doesn't project postingKey; the base SK (always projected) carries it.
    assert [r["SK"] for r in rows] == ["MATCH#jobicy.2", "MATCH#jobicy.1"]
    for row in rows:
        assert row["title"] == row["SK"].removeprefix("MATCH#") + " Engineer"
        assert (row["company"], row["location"]) == ("Example", "Remote")
        stored = table.get_item(Key={"PK": row["PK"], "SK": row["SK"]}, ConsistentRead=True)["Item"]
        for field in ("title", "company", "location"):
            assert row[field] == stored[field] == stored["postingSnapshot"][field]
        assert "postingSnapshot" not in row
    assert set(rows[0]) <= {"PK", "SK", "GSI3PK", "GSI3SK", "createdAt", "renderStatus", "notifyStatus",
                            "appliedAt", "generation", "pdfKey", "title", "company", "location"}


def test_ap10_matches_waiting_for_a_digest(table):
    put(table, new_match(ALICE, "jobicy.1", "2026-11-20T14:20:00Z", mode="hourly"))
    put(table, new_match(BOB, "jobicy.2", "2026-11-20T14:30:00Z", mode="daily"))
    bucket = k.digest_bucket_gsi2pk("hourly", "2026-11-20T15")
    rows = table.query(IndexName="GSI2", KeyConditionExpression=Key("GSI2PK").eq(bucket))["Items"]
    assert [r["SK"] for r in rows] == ["MATCH#jobicy.1"]


def test_ap11_delivery_state_update_is_conditional_on_generation(table):
    put(table, {**new_match(ALICE, "jobicy.1", "2026-12-01T10:00:00Z"), "generation": 2, "renderStatus": "pending"})
    update = dict(Key=k.match(ALICE, "jobicy.1"), UpdateExpression="SET renderStatus = :s",
                  ConditionExpression="generation = :g")
    table.update_item(**update, ExpressionAttributeValues={":s": "rendered", ":g": 2})
    with pytest.raises(ClientError):
        table.update_item(**update, ExpressionAttributeValues={":s": "failed", ":g": 1})
    assert table.get_item(Key=k.match(ALICE, "jobicy.1"))["Item"]["renderStatus"] == "rendered"


def test_ap14_mark_and_unmark_applied(table):
    put(table, new_match(ALICE, "jobicy.1", "2026-12-01T10:00:00Z"))
    table.update_item(Key=k.match(ALICE, "jobicy.1"), UpdateExpression="SET appliedAt = :t",
                      ExpressionAttributeValues={":t": "2026-12-02T09:00:00Z"})
    table.update_item(Key=k.match(ALICE, "jobicy.1"), UpdateExpression="REMOVE appliedAt")
    assert "appliedAt" not in table.get_item(Key=k.match(ALICE, "jobicy.1"))["Item"]


def test_ap23_recent_postings_newest_published_first(table):
    for key, published in [("jobicy.1", "2026-11-20T10:00:00Z"), ("jobicy.2", "2026-12-01T10:00:00Z"),
                           ("jobicy.3", "2026-12-02T10:00:00Z")]:
        put(table, {**k.posting(key), "itemType": "Posting", "title": "Intern", "description": "long",
                    **k.recent_postings_gsi1(FEED, published, key)})
    rows = table.query(IndexName="GSI1", ScanIndexForward=False,
                       KeyConditionExpression=Key("GSI1PK").eq(k.recent_postings_gsi1pk(FEED))
                       & Key("GSI1SK").gte("2026-11-25T10:00:00Z"))["Items"]
    assert [r["GSI1SK"].split("#")[1] for r in rows] == ["jobicy.3", "jobicy.2"]
    assert "description" not in rows[0]  # GSI1 projection (DB-T01 criterion 5)


def test_ap24_pending_discoveries_query_then_acknowledge(table):
    put(table, {**k.discovery_checkpoint(), "itemType": "DiscoveryCheckpoint"})
    for key in ("jobicy.1", "jobicy.2"):
        put(table, {**k.pending_discovery_item(FEED, key), "itemType": "PendingDiscovery", "postingKey": key})
    query = dict(KeyConditionExpression=Key("PK").eq(k.source_pk(FEED)) & Key("SK").begins_with(k.PENDING_PREFIX))
    assert [r["postingKey"] for r in table.query(**query)["Items"]] == ["jobicy.1", "jobicy.2"]
    table.delete_item(Key=k.pending_discovery_item(FEED, "jobicy.1"))
    assert [r["postingKey"] for r in table.query(**query)["Items"]] == ["jobicy.2"]


def test_ap25_checkpoint_claim_is_fenced(table):
    claim = dict(Key=k.discovery_checkpoint(), UpdateExpression="SET leaseOwner = :o, leaseUntil = :u, itemType = :t",
                 ConditionExpression="attribute_not_exists(leaseUntil) OR leaseUntil <= :now")
    table.update_item(**claim, ExpressionAttributeValues={":o": "w1", ":u": 200, ":t": "DiscoveryCheckpoint", ":now": 100})
    with pytest.raises(ClientError):
        table.update_item(**claim, ExpressionAttributeValues={":o": "w2", ":u": 300, ":t": "DiscoveryCheckpoint", ":now": 150})
    table.update_item(**claim, ExpressionAttributeValues={":o": "w2", ":u": 400, ":t": "DiscoveryCheckpoint", ":now": 250})
    assert table.get_item(Key=k.discovery_checkpoint())["Item"]["leaseOwner"] == "w2"


# DB-AP26 (DB-I04 amendment D, Proposed): the Matcher recovery sweep's fenced checkpoint.

CLAIM = ("SET leaseOwner = :me, leaseUntil = :until, itemType = :t, updatedAt = :now, "
         "leaseGeneration = if_not_exists(leaseGeneration, :zero) + :one, "
         "sweepStartedAt = if_not_exists(sweepStartedAt, :now)")
FENCE = "leaseOwner = :me AND leaseGeneration = :gen"


def claim_recovery(table, me, now, lease=150):
    item = table.update_item(
        Key=k.recovery_checkpoint(), UpdateExpression=CLAIM, ReturnValues="ALL_NEW",
        ConditionExpression="attribute_not_exists(PK) OR leaseUntil <= :now",
        ExpressionAttributeValues={":me": me, ":until": now + lease, ":t": "RecoveryCheckpoint", ":now": now,
                                   ":zero": 0, ":one": 1})["Attributes"]
    k.check_item(item)
    return item


def save_page(table, me, gen, now, last_evaluated_key):
    if last_evaluated_key is None:  # a full sweep: clear the cursor
        update, values = ("REMOVE lastEvaluatedKey, sweepStartedAt SET lastSweepCompletedAt = :now, updatedAt = :now",
                          {":now": now})
    else:
        update, values = "SET lastEvaluatedKey = :lek, updatedAt = :now", {":lek": last_evaluated_key, ":now": now}
    table.update_item(Key=k.recovery_checkpoint(), UpdateExpression=update, ConditionExpression=FENCE,
                      ExpressionAttributeValues={**values, ":me": me, ":gen": gen})


def test_ap26_recovery_sweep_resumes_from_its_checkpoint_and_clears_after_a_full_sweep(table):
    for i in range(5):
        put(table, {**k.work(ALICE, f"new:jobicy.{i}"), "itemType": "Work", "state": "pending"})
    seen = []
    for run, now in enumerate((1000, 4600, 8200, 11800)):  # one page of two items per hourly run
        cp = claim_recovery(table, f"run{run}", now)
        start = {"ExclusiveStartKey": cp["lastEvaluatedKey"]} if "lastEvaluatedKey" in cp else {}
        page = table.scan(Limit=2, **start)
        seen += [i["SK"] for i in page["Items"] if i["itemType"] == "Work"]  # the sweep skips its checkpoint
        save_page(table, f"run{run}", cp["leaseGeneration"], now, page.get("LastEvaluatedKey"))
        if "LastEvaluatedKey" not in page:
            break
    assert sorted(seen) == sorted(f"WORK#new:jobicy.{i}" for i in range(5))  # no page skipped or repeated
    done = table.get_item(Key=k.recovery_checkpoint())["Item"]
    assert "lastEvaluatedKey" not in done and done["lastSweepCompletedAt"] == now
    nxt = claim_recovery(table, "next", 20000)
    assert "lastEvaluatedKey" not in nxt and nxt["sweepStartedAt"] == 20000  # a new sweep starts from the top


def test_ap26_a_concurrent_run_cannot_claim_and_a_stale_run_cannot_move_the_cursor(table):
    first = claim_recovery(table, "first", 1000)
    with pytest.raises(ClientError, match="ConditionalCheckFailed"):
        claim_recovery(table, "second", 1100)  # lease still held: exit without scanning
    taken = claim_recovery(table, "third", 1150)  # lease expired: taken over
    assert taken["leaseGeneration"] == first["leaseGeneration"] + 1
    with pytest.raises(ClientError, match="ConditionalCheckFailed"):
        save_page(table, "first", first["leaseGeneration"], 1160, {"PK": "USER#x", "SK": "WORK#y"})
    save_page(table, "third", taken["leaseGeneration"], 1170, {"PK": "USER#a", "SK": "WORK#b"})
    assert table.get_item(Key=k.recovery_checkpoint())["Item"]["lastEvaluatedKey"] == {"PK": "USER#a", "SK": "WORK#b"}


def test_criterion_4_one_students_query_never_returns_anothers_items(table):
    put(table, {**k.profile(ALICE), "itemType": "Profile"})
    put(table, {**k.profile(BOB), "itemType": "Profile"})
    put(table, new_match(BOB, "jobicy.1", "2026-12-01T10:00:00Z"))
    own = table.query(KeyConditionExpression=Key("PK").eq(k.user_pk(ALICE)))["Items"]
    feed = table.query(IndexName="GSI3", KeyConditionExpression=Key("GSI3PK").eq(k.matches_gsi3pk(ALICE)))["Items"]
    assert [r["PK"] for r in own] == [k.user_pk(ALICE)] and feed == []


# --- DB-AP02 and DB-AP03: the experience bank, driven through libs/experience_bank -------------------------
# The package owns the DOC# layout (DOC#CURRENT, DOC#UPLOAD#{docId}, DOC#ITEM#{docId}.{nnnn}), so these tests
# seed and read it only with the package's own helpers (EB-010). Its own tests (EB-T01 to EB-T05) go deeper.

BUCKET = "froop-test-uploads"


@pytest.fixture
def bank(table):
    s3 = boto3.client("s3", region_name="us-east-1")
    s3.create_bucket(Bucket=BUCKET)
    return ExperienceBank(table, s3, BUCKET)


def _bank_doc_ids(result):
    sections = [s for group in result["sections"].values() for s in group]
    return {s["itemId"].split(".")[0] for s in sections}


def test_ap02_current_bank_is_the_pointer_then_that_uploads_items(table, bank):
    seed_bank(table, ALICE, "docA")
    seed_bank(table, ALICE, "docB", current=False)  # an upload the pointer does not name
    seed_bank(table, BOB, "docA")
    result = bank.get_bank(ALICE)
    assert result["docId"] == "docA"
    assert _bank_doc_ids(result) == {"docA"}
    assert {i["docId"] for i in store.all_item_keys(table, ALICE)} == {"docA", "docB"}  # docB's items exist, unread
    assert bank.get_bank("cccccccc-0000-0000-0000-000000000003")["docId"] is None


def test_ap03_replace_bank_writes_new_items_switches_pointer_then_deletes_old(table, bank):
    seed_bank(table, ALICE, "docA", uploaded_at="2000-01-01T00:00:00.000000Z")
    doc = bank.create_upload(ALICE)["docId"]
    bank.mark_file_arrived(ALICE, doc)
    assert bank.get_bank(ALICE)["docId"] == "docA"  # until the switch, readers still see the old bank
    assert bank.store_bank(ALICE, doc, sample_items(doc)) is True
    result = bank.get_bank(ALICE)
    assert result["docId"] == doc and _bank_doc_ids(result) == {doc}
    assert {i["docId"] for i in store.all_item_keys(table, ALICE)} == {doc}  # the old items are deleted


# --- DB-AP13: matches in the regeneration window ----------------------------------------------------------

NOW = 1_800_000_000


def _jobicy_posting(key, availability, expires_at):
    return {**k.posting(key), "itemType": "Posting", "provider": "jobicy", "availability": availability,
            "expiresAt": expires_at}


def _is_open(posting, now=NOW):
    """The eligibility fields discovery writes (DB-I04 amendment B): advertised and not yet expired."""
    return posting["availability"] == "advertised" and int(posting["expiresAt"]) > now


def test_ap13_matches_in_the_window_not_applied_and_posting_still_open(table):
    for key in ("jobicy.1", "jobicy.2", "jobicy.3", "jobicy.4", "jobicy.5"):
        put(table, new_match(ALICE, key, "2026-12-01T10:00:00Z"))
    put(table, new_match(BOB, "jobicy.9", "2026-12-01T10:00:00Z"))
    table.update_item(Key=k.match(ALICE, "jobicy.2"), UpdateExpression="SET appliedAt = :t",
                      ExpressionAttributeValues={":t": "2026-12-02T09:00:00Z"})
    put(table, _jobicy_posting("jobicy.1", "advertised", NOW + 3600))   # open
    put(table, _jobicy_posting("jobicy.2", "advertised", NOW + 3600))   # open, but applied
    put(table, _jobicy_posting("jobicy.3", "unavailable", NOW + 3600))  # no longer advertised
    put(table, _jobicy_posting("jobicy.4", "advertised", NOW - 1))      # expired; jobicy.5 has no posting
    rows = table.query(KeyConditionExpression=Key("PK").eq(k.user_pk(ALICE)) & Key("SK").begins_with("MATCH#"),
                       FilterExpression=Attr("appliedAt").not_exists())["Items"]
    chosen = []
    for row in rows:
        posting = table.get_item(Key=k.posting(row["postingKey"])).get("Item")
        if posting and _is_open(posting):
            chosen.append(row["postingKey"])
    assert chosen == ["jobicy.1"]


# --- DB-AP16 and criterion 2: the one scan, paginated, resumed from a saved position ----------------------

def test_ap16_recovery_scan_is_paginated_and_resumes_from_a_saved_position(table):
    due = {f"new:jobicy.{n}" for n in range(1, 6)}
    for work_id in due:
        put(table, {**k.work(ALICE, work_id), "itemType": "Work", "state": "pending"})
    put(table, {**k.work(BOB, "new:jobicy.1"), "itemType": "Work", "state": "complete"})
    put(table, {**k.work(BOB, "new:jobicy.2"), "itemType": "Work", "state": "ranking", "leaseUntil": 100})
    put(table, {**k.profile(ALICE), "itemType": "Profile"})
    scan = dict(Limit=3, FilterExpression=Attr("itemType").eq("Work")
                & (Attr("state").eq("pending") | (Attr("state").eq("ranking") & Attr("leaseUntil").lt(200))))

    found, pages, saved = [], 0, None
    first = table.scan(**scan)
    pages += 1
    found += [(r["PK"], r["SK"]) for r in first["Items"]]
    saved = first.get("LastEvaluatedKey")  # persisted by the caller, then used by a later invocation
    assert saved is not None, "the scan must be paginated"
    while saved:
        page = table.scan(**scan, ExclusiveStartKey=saved)
        pages += 1
        found += [(r["PK"], r["SK"]) for r in page["Items"]]
        saved = page.get("LastEvaluatedKey")
    assert pages > 1
    assert len(found) == len(set(found)) == 6  # nothing skipped, nothing repeated
    assert {sk.removeprefix("WORK#") for pk, sk in found if pk == k.user_pk(ALICE)} == due


# --- DB-AP17: reserve budget once across three counters ---------------------------------------------------

def _reserve(table, sub, attempt_id, amount, now, cap=100):
    hour, day = k.utc_hour(now), k.utc_date(now)
    add = "ADD reservedMicroUsd :a SET itemType = :t"
    under_cap = "attribute_not_exists(reservedMicroUsd) OR reservedMicroUsd <= :room"
    values = {":a": amount, ":t": "CostCounter", ":room": cap - amount}
    counters = [k.user_cost_hour(sub, hour), k.platform_cost_hour(hour), k.platform_cost_day(day)]
    table.meta.client.transact_write_items(TransactItems=[
        {"Put": {"TableName": table.name, "ConditionExpression": "attribute_not_exists(PK)",
                 "Item": k.check_item({**k.cost_reservation(sub, attempt_id), "itemType": "CostReservation",
                                       "upperBoundMicroUsd": amount})}},
        *[{"Update": {"TableName": table.name, "Key": key, "UpdateExpression": add,
                      "ConditionExpression": under_cap, "ExpressionAttributeValues": values}} for key in counters],
    ])
    return counters


def test_ap17_reservation_is_made_once_and_increments_all_three_counters(table):
    now = datetime(2026, 12, 1, 10, 30, tzinfo=timezone.utc)
    counters = _reserve(table, ALICE, "attempt-1", 40, now)
    assert [table.get_item(Key=c)["Item"]["reservedMicroUsd"] for c in counters] == [40, 40, 40]
    assert table.get_item(Key=k.cost_reservation(ALICE, "attempt-1"))["Item"]["itemType"] == "CostReservation"
    with pytest.raises(ClientError) as err:  # the same attempt again changes nothing
        _reserve(table, ALICE, "attempt-1", 40, now)
    assert err.value.response["Error"]["Code"] == "TransactionCanceledException"
    assert [table.get_item(Key=c)["Item"]["reservedMicroUsd"] for c in counters] == [40, 40, 40]


def test_ap17_a_cap_hit_on_any_counter_cancels_the_whole_transaction(table):
    now = datetime(2026, 12, 1, 10, 30, tzinfo=timezone.utc)
    counters = _reserve(table, ALICE, "attempt-1", 80, now)
    with pytest.raises(ClientError):  # Bob's own counter is fine, but the platform's would pass 100
        _reserve(table, BOB, "attempt-2", 30, now)
    assert "Item" not in table.get_item(Key=k.cost_reservation(BOB, "attempt-2"))
    assert "Item" not in table.get_item(Key=k.user_cost_hour(BOB, k.utc_hour(now)))
    assert [table.get_item(Key=c)["Item"].get("reservedMicroUsd") for c in counters[1:]] == [80, 80]


# --- DB-AP21 and DB-AP22: regeneration (DB-I04 amendment A) -----------------------------------------------

# _admit is a test-side copy of the admission transaction, to check the key layout and conditions only. The
# production transaction is services/api/froop_api/regeneration.py; its own tests (services/api/tests/
# test_regeneration.py) are the check of it (for example, it treats a match with no generation as generation 1).
def _admit(table, sub, request_id, posting_key, per_match=True):
    work_id = k.match_regeneration_work_id(request_id, posting_key)
    match_cond = "attribute_exists(PK) AND attribute_not_exists(activeRegenerationRequestId)"
    if per_match:
        match_cond += " AND renderStatus <> :pending"
    items = []
    if per_match:
        items.append({"Put": {"TableName": table.name, "ConditionExpression": "attribute_not_exists(SK)",
                              "Item": k.check_item({**k.regeneration_request(sub, request_id),
                                                    "itemType": "RegenerationRequest", "postingKey": posting_key,
                                                    "workId": work_id})}})
    items.append({"Put": {"TableName": table.name, "ConditionExpression": "attribute_not_exists(SK)",
                          "Item": k.check_item({**k.work(sub, work_id), "itemType": "Work",
                                                "workType": "per_match_regenerate", "postingKey": posting_key,
                                                "requestId": request_id, "state": "pending"})}})
    values = {":rid": request_id, ":one": 1}
    if per_match:
        values[":pending"] = "pending"
    items.append({"Update": {"TableName": table.name, "Key": k.match(sub, posting_key),
                             "UpdateExpression": "SET activeRegenerationRequestId = :rid, generation = generation + :one, "
                                                 "activeRegenerationGeneration = generation + :one",
                             "ConditionExpression": match_cond, "ExpressionAttributeValues": values}})
    table.meta.client.transact_write_items(TransactItems=items)


def _match_with_generation(table, sub, key, render_status="rendered"):
    put(table, {**new_match(sub, key, "2026-12-01T10:00:00Z"), "generation": 1, "renderStatus": render_status})


def test_ap21_admission_writes_request_key_work_and_active_request_together(table):
    _match_with_generation(table, ALICE, "jobicy.1")
    rid = str(uuid.uuid4())
    _admit(table, ALICE, rid, "jobicy.1")
    match = table.get_item(Key=k.match(ALICE, "jobicy.1"))["Item"]
    assert (match["activeRegenerationRequestId"], match["generation"], match["activeRegenerationGeneration"]) == (rid, 2, 2)
    assert table.get_item(Key=k.regeneration_request(ALICE, rid))["Item"]["postingKey"] == "jobicy.1"
    assert table.get_item(Key=k.work(ALICE, k.match_regeneration_work_id(rid, "jobicy.1")))["Item"]["state"] == "pending"


def test_ap21_a_second_request_or_a_replay_changes_nothing(table):
    _match_with_generation(table, ALICE, "jobicy.1")
    rid, other = str(uuid.uuid4()), str(uuid.uuid4())
    _admit(table, ALICE, rid, "jobicy.1")
    for again in (rid, other):  # same key replayed, and a different key while one is active
        with pytest.raises(ClientError) as err:
            _admit(table, ALICE, again, "jobicy.1")
        assert err.value.response["Error"]["Code"] == "TransactionCanceledException"
    assert table.get_item(Key=k.match(ALICE, "jobicy.1"))["Item"]["generation"] == 2
    assert "Item" not in table.get_item(Key=k.regeneration_request(ALICE, other))
    assert "Item" not in table.get_item(Key=k.work(ALICE, k.match_regeneration_work_id(other, "jobicy.1")))


def test_ap21_per_match_is_refused_while_rendering_but_a_fan_out_child_is_admitted(table):
    _match_with_generation(table, ALICE, "jobicy.1", render_status="pending")
    with pytest.raises(ClientError):
        _admit(table, ALICE, str(uuid.uuid4()), "jobicy.1")
    assert table.get_item(Key=k.match(ALICE, "jobicy.1"))["Item"]["generation"] == 1
    parent = k.upload_regeneration_work_id("doc7")
    _admit(table, ALICE, parent, "jobicy.1", per_match=False)
    assert table.get_item(Key=k.match(ALICE, "jobicy.1"))["Item"]["generation"] == 2
    with pytest.raises(ClientError):  # a repeated page creates nothing new
        _admit(table, ALICE, parent, "jobicy.1", per_match=False)
    assert table.get_item(Key=k.match(ALICE, "jobicy.1"))["Item"]["generation"] == 2


def test_ap21_a_missing_match_is_not_created_by_admission(table):
    with pytest.raises(ClientError):
        _admit(table, ALICE, str(uuid.uuid4()), "jobicy.404")
    assert table.scan()["Items"] == []


def test_ap22_fan_out_cursor_is_saved_per_page_and_resumes_without_skipping(table):
    command = k.work(ALICE, k.upload_regeneration_work_id("doc7"))
    put(table, {**command, "itemType": "Work", "workType": "upload_regenerate", "state": "pending"})
    keys = [f"jobicy.{n}" for n in range(1, 6)]
    for key in keys:
        put(table, new_match(ALICE, key, "2026-12-01T10:00:00Z"))
    put(table, new_match(BOB, "jobicy.1", "2026-12-01T10:00:00Z"))
    query = dict(KeyConditionExpression=Key("PK").eq(k.user_pk(ALICE)) & Key("SK").begins_with("MATCH#"), Limit=2)

    seen = []
    page = table.query(**query)
    seen += [r["postingKey"] for r in page["Items"]]
    cursor = page["LastEvaluatedKey"]
    table.update_item(Key=command, UpdateExpression="SET fanoutCursor = :c", ExpressionAttributeValues={":c": json.dumps(cursor)})
    # a retry, in a new invocation, starts from the stored cursor
    while True:
        stored = json.loads(table.get_item(Key=command)["Item"]["fanoutCursor"])
        page = table.query(**query, ExclusiveStartKey=stored)
        seen += [r["postingKey"] for r in page["Items"]]
        if "LastEvaluatedKey" not in page:
            break
        table.update_item(Key=command, UpdateExpression="SET fanoutCursor = :c",
                          ExpressionAttributeValues={":c": json.dumps(page["LastEvaluatedKey"])})
    assert seen == keys
