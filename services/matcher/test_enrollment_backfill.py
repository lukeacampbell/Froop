import json
from unittest.mock import Mock, patch

from botocore.exceptions import ClientError
import pytest

from enrollment_backfill import backfill_subscription
from froop_keys import JOBICY_SOURCE_ID, settings, subscription, work
from jobicy_postings import _encode, _utc_iso
from match_dispatch import recover_pending_page, send_pending_reference
from test_discovery_fanout import read, subscribe
from test_jobicy_postings import NOW, _put_posting, db


def enroll(db, sub="alice", **filters):
    subscribe(db, sub, **filters)
    key = subscription(sub, JOBICY_SOURCE_ID)
    key = {k: key[k] for k in ("PK", "SK")}
    db[0].update_item(TableName=db[1], Key=_encode(key), UpdateExpression="SET createdAt = :at",
                      ExpressionAttributeValues=_encode({":at": _utc_iso(NOW)}))
    return key


def backfill(db, **kwargs):
    return backfill_subscription(*db, "alice", _utc_iso(NOW), clock=lambda: NOW + 60, **kwargs)


def test_newest_25_after_filters_and_enrollment_cutoff(db):
    enroll(db, titleIncludes=["engineer"])
    for i in range(1, 41):
        _put_posting(*db, i, title="Teacher" if i < 8 else "Engineer", published_at=_utc_iso(NOW-i))
    _put_posting(*db, 88, published_at=_utc_iso(NOW + 1))
    _put_posting(*db, 89, published_at=_utc_iso(NOW), expires_at=NOW + 60)
    keys = backfill(db, page_size=4)
    assert keys == [f"jobicy.{i}" for i in range(8, 33)]
    for key in keys:
        assert read(db, work("alice", "new:" + key))["discoveryOrigin"] == "subscription_backfill"
    assert read(db, work("alice", "new:jobicy.33")) is None


def test_window_edges_and_backfill_dispatch(db):
    enroll(db)
    for i, age in enumerate([0, 7 * 86400, 7 * 86400 + 1], start=1):
        _put_posting(*db, i, published_at=_utc_iso(NOW-age))
    assert backfill(db) == ["jobicy.1", "jobicy.2"]
    sqs = Mock()
    assert send_pending_reference(*db, sqs, "queue", "alice", "new:jobicy.1")
    recover_pending_page(*db, sqs, "queue")
    assert sqs.send_message.call_count == 2
    assert {json.loads(call.kwargs["MessageBody"])["workId"] for call in sqs.send_message.call_args_list} == {
        "new:jobicy.1", "new:jobicy.2"}


def test_replay_after_lost_response_keeps_original_selection_and_live_work(db):
    enroll(db)
    _put_posting(*db, 1)
    key = work("alice", "new:jobicy.1")
    old = {**key, "itemType": "Work", "workType": "new_match", "state": "ranking", "attemptCount": 3}
    db[0].put_item(TableName=db[1], Item=_encode(old))
    write = db[0].transact_write_items

    def lost(**args):
        write(**args)
        raise TimeoutError("lost transaction acknowledgement")

    with patch.object(db[0], "transact_write_items", side_effect=lost), pytest.raises(TimeoutError):
        backfill(db)
    _put_posting(*db, 2, published_at=_utc_iso(NOW))
    assert backfill(db) == ["jobicy.1"]
    assert read(db, key) == old
    assert read(db, work("alice", "new:jobicy.2")) is None


@pytest.mark.parametrize("race", ["unsubscribe", "filter", "posting"])
def test_transaction_rechecks_eligibility_and_rolls_back(db, race):
    member = enroll(db)
    _put_posting(*db, 1)
    _put_posting(*db, 2)
    client, table = db
    write = client.transact_write_items

    def change(**args):
        if race == "unsubscribe":
            client.delete_item(TableName=table, Key=_encode(member))
        elif race == "filter":
            client.put_item(TableName=table, Item=_encode({**settings("alice"), "titleExcludes": ["Engineer"]}))
        else:
            _put_posting(*db, 2, availability="withdrawn")
        return write(**args)

    with patch.object(client, "transact_write_items", side_effect=change), pytest.raises(ClientError):
        backfill(db)
    assert all(read(db, work("alice", key)) is None for key in
               ("new:jobicy.1", "new:jobicy.2", "backfill:" + JOBICY_SOURCE_ID))
    assert backfill(db) == (["jobicy.1"] if race == "posting" else [])


def test_empty_selection_is_final_and_old_enrollment_cannot_run(db):
    enroll(db)
    assert backfill(db) == []
    _put_posting(*db, 1)
    assert backfill(db) == []
    assert backfill_subscription(*db, "alice", _utc_iso(NOW-3600)) == []
    assert read(db, work("alice", "new:jobicy.1")) is None



def test_two_enrollments_racing_commit_only_one_selection(db):
    enroll(db)
    _put_posting(*db, 1)
    write = db[0].transact_write_items

    def interleave(**args):
        with patch.object(db[0], "transact_write_items", side_effect=write):
            assert backfill(db) == ["jobicy.1"]
        return write(**args)

    with patch.object(db[0], "transact_write_items", side_effect=interleave), pytest.raises(ClientError):
        backfill(db)
    assert backfill(db) == ["jobicy.1"]
    assert read(db, work("alice", "new:jobicy.1"))["attemptCount"] == 0
