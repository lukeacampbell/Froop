"""DB-T03: access-pattern tests against moto, using the shared table (DB-T01 criterion 7).

Started 2026-12-02. Not yet covered here: DB-AP02/AP03 (tested through
libs/experience_bank, EB-T01), DB-AP13, DB-AP16 (criterion 2, paginated scan),
DB-AP17 (the budget transaction), and DB-AP21/AP22 (wait on DB-I04 amendment A).
DB-AP26 (the recovery checkpoint) follows DB-I04 amendment D, which is Proposed.
"""
from datetime import datetime, timezone

import boto3
import pytest
from boto3.dynamodb.conditions import Key
from botocore.exceptions import ClientError
from moto import mock_aws

import froop_keys as k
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
