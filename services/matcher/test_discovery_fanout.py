import json
from unittest.mock import patch

import boto3
from botocore.exceptions import ClientError
from moto import mock_aws
import pytest

from discovery_fanout import fanout_pending_page
from froop_keys import JOBICY_SOURCE_ID, pending_discovery_item, settings, subscription, work
from froop_keys.testing import create_table
from jobicy_postings import _decode, _encode
from test_jobicy_postings import NOW, _put_posting


JOB = "jobicy.1"
MARK = pending_discovery_item(JOBICY_SOURCE_ID, JOB)


@pytest.fixture
def db():
    with mock_aws():
        client = boto3.client("dynamodb", region_name="us-east-1")
        table = create_table(client)
        _put_posting(client, table, 1)
        client.put_item(TableName=table, Item=_encode(dict(MARK, itemType="PendingDiscovery",
                                                          postingKey=JOB, createdAt=NOW)))
        yield client, table


def subscribe(db, sub, **filters):
    client, table = db
    row = dict(subscription(sub, JOBICY_SOURCE_ID), itemType="Subscription", sourceId=JOBICY_SOURCE_ID)
    client.put_item(TableName=table, Item=_encode(row))
    client.put_item(TableName=table, Item=_encode(dict(settings(sub), itemType="Settings", **filters)))


def read(db, key):
    client, table = db
    raw = client.get_item(TableName=table, Key=_encode(key)).get("Item")
    return _decode(raw) if raw else None


def run(db, **kwargs):
    return fanout_pending_page(*db, JOB, clock=lambda: NOW, **kwargs)


def test_crash_after_first_work_resumes_without_overwriting_progress(db):
    subscribe(db, "alice")
    subscribe(db, "bob")
    client, table = db
    write = client.transact_write_items

    def crash(**kwargs):
        write(**kwargs)
        raise TimeoutError("lost acknowledgement")

    with patch.object(client, "transact_write_items", side_effect=crash), pytest.raises(TimeoutError):
        run(db)
    alice = work("alice", "new:" + JOB)
    assert read(db, alice)["state"] == "pending"
    assert read(db, work("bob", "new:" + JOB)) is None
    assert read(db, MARK) is not None
    client.update_item(TableName=table, Key=_encode(alice), UpdateExpression="SET #s = :v",
                       ExpressionAttributeNames={"#s": "state"}, ExpressionAttributeValues=_encode({":v": "ranking"}))
    assert run(db) == "complete"
    assert read(db, alice)["state"] == "ranking"
    assert read(db, work("bob", "new:" + JOB))["postingKey"] == JOB
    assert read(db, MARK) is None
    assert run(db) == "already_handled"


def test_pages_filter_and_recheck_unsubscribed_candidates(db):
    for sub in ("alice", "bob", "charlie"):
        subscribe(db, sub, titleIncludes=["Teacher"] if sub == "bob" else [])
    client, table = db
    query = client.query

    def unsubscribe_after_query(**kwargs):
        response = query(**kwargs)
        member = subscription("alice", JOBICY_SOURCE_ID)
        client.delete_item(TableName=table, Key=_encode({k: member[k] for k in ("PK", "SK")}))
        return response

    with patch.object(client, "query", side_effect=unsubscribe_after_query):
        assert run(db, page_size=1) == "more"
    assert "subscriberCursor" in read(db, MARK)
    while run(db, page_size=1) == "more":
        pass
    assert read(db, work("alice", "new:" + JOB)) is None
    assert read(db, work("bob", "new:" + JOB)) is None
    assert read(db, work("charlie", "new:" + JOB))["state"] == "pending"


def test_expired_posting_records_terminal_result_before_ack(db):
    subscribe(db, "alice")
    _put_posting(*db, 1, expires_at=NOW)
    logs = []
    assert run(db, log=logs.append) == "posting_expired"
    entry, metric = map(json.loads, logs)
    assert entry["message"] == "posting_expired" and entry["postingKey"] == JOB and entry["sourceId"]
    assert metric["ExpiredPostings"] == 1 and metric["_aws"]["CloudWatchMetrics"][0]["Dimensions"] == [[]]
    assert read(db, MARK) is None
    assert read(db, work("alice", "new:" + JOB)) is None


def test_operational_failure_keeps_pending_work(db):
    subscribe(db, "alice")
    err = ClientError({"Error": {"Code": "TransactionCanceledException"},
                       "CancellationReasons": [{"Code": "ThrottlingError"}]}, "TransactWriteItems")
    with patch.object(db[0], "transact_write_items", side_effect=err), pytest.raises(ClientError):
        run(db)
    assert read(db, MARK) is not None

def test_refresh_between_expiry_read_and_ack_preserves_pending(db):
    client, table = db
    subscribe(db, "alice")
    _put_posting(client, table, 1, expires_at=NOW)
    write = client.transact_write_items

    def refresh(**kwargs):
        _put_posting(client, table, 1, expires_at=NOW + 86400)
        return write(**kwargs)

    with patch.object(client, "transact_write_items", side_effect=refresh), pytest.raises(ClientError):
        run(db)
    assert read(db, MARK) is not None
    assert run(db) == "complete"
    assert read(db, work("alice", "new:" + JOB))["state"] == "pending"


def test_missing_settings_skips_subscriber(db):
    subscribe(db, "alice")
    db[0].delete_item(TableName=db[1], Key=_encode(settings("alice")))
    assert run(db) == "complete"
    assert read(db, work("alice", "new:" + JOB)) is None


def test_changed_settings_cancel_admission_until_retried(db):
    subscribe(db, "alice")
    write = db[0].transact_write_items

    def change(**kwargs):
        subscribe(db, "alice", titleExcludes=["Engineer"])
        return write(**kwargs)

    with patch.object(db[0], "transact_write_items", side_effect=change), pytest.raises(ClientError):
        run(db)
    assert read(db, MARK) and read(db, work("alice", "new:" + JOB)) is None
    assert run(db) == "complete"
