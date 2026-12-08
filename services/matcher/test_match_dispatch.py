"""Offline DynamoDB-to-SQS handoff and recovery, including uncertain send results."""
import json
from unittest.mock import patch

import boto3
import pytest

from froop_keys import work
from jobicy_postings import _encode
from match_dispatch import recover_pending_page
from test_discovery_fanout import db, JOB, MARK, read, run, subscribe


@pytest.fixture
def queue(db):
    client = boto3.client("sqs", region_name="us-east-1")
    return client, client.create_queue(QueueName="matcher")["QueueUrl"]


def drain(queue):
    sqs, url = queue
    rows = sqs.receive_message(QueueUrl=url, MaxNumberOfMessages=10).get("Messages", [])
    return [json.loads(row["Body"]) for row in rows]


def recover(db, queue):
    cursor = None
    while True:
        cursor = recover_pending_page(*db, *queue, cursor=cursor, page_size=1)
        if cursor is None:
            return


def reference(sub):
    return {"schemaVersion": 1, "sub": sub, "workId": "new:" + JOB}


def test_normal_fanout_sends_only_committed_references(db, queue):
    subscribe(db, "alice")
    subscribe(db, "bob", titleIncludes=["teacher"])
    sqs, url = queue
    send = sqs.send_message

    def observe_commit(**kwargs):
        assert read(db, work("alice", "new:" + JOB))["state"] == "pending"
        return send(**kwargs)

    with patch.object(sqs, "send_message", side_effect=observe_commit):
        assert run(db, sqs=sqs, queue_url=url) == "complete"
    assert drain(queue) == [reference("alice")]
    assert read(db, MARK) is None
    recover(db, queue)
    assert drain(queue) == []


def test_failed_send_leaves_work_and_page_recoverable(db, queue):
    subscribe(db, "alice")
    sqs, url = queue
    with patch.object(sqs, "send_message", side_effect=TimeoutError), pytest.raises(TimeoutError):
        run(db, sqs=sqs, queue_url=url)
    key = work("alice", "new:" + JOB)
    assert "matchQueueSentAt" not in read(db, key)
    assert read(db, MARK)
    recover(db, queue)
    assert "matchQueueSentAt" in read(db, key)
    assert run(db, sqs=sqs, queue_url=url) == "complete"
    assert drain(queue) == [reference("alice")]


def test_lost_send_response_replays_same_work_identity(db, queue):
    subscribe(db, "alice")
    sqs, url = queue
    send = sqs.send_message

    def lose_response(**kwargs):
        send(**kwargs)
        raise TimeoutError()

    with patch.object(sqs, "send_message", side_effect=lose_response), pytest.raises(TimeoutError):
        run(db, sqs=sqs, queue_url=url)
    recover(db, queue)
    assert drain(queue) == [reference("alice")] * 2
    assert read(db, work("alice", "new:" + JOB))["attemptCount"] == 0


def test_recovery_after_fanout_ack_skips_claimed_work(db, queue):
    subscribe(db, "alice")
    subscribe(db, "bob")
    assert run(db) == "complete"
    client, table = db
    client.update_item(TableName=table, Key=_encode(work("alice", "new:" + JOB)),
                       UpdateExpression="SET #s = :s", ExpressionAttributeNames={"#s": "state"},
                       ExpressionAttributeValues=_encode({":s": "ranking"}))
    recover(db, queue)
    assert drain(queue) == [reference("bob")]


def parked(db, sub, state, **attrs):
    key = work(sub, "new:" + JOB)
    row = {**key, "workId": "new:" + JOB, "requestId": "new:" + JOB, "itemType": "Work",
           "workType": "new_match", "state": state, "generation": 1, "leaseGeneration": 4,
           "attemptCount": 2, "createdAt": 1, "matchQueueSentAt": 5, **attrs}
    db[0].put_item(TableName=db[1], Item=_encode(row))
    return key


def sweep(db, queue, bank, page_size=100):
    cursor = None
    while True:
        cursor = recover_pending_page(*db, *queue, current_doc_id=bank, clock=lambda: 100,
                                      cursor=cursor, page_size=page_size)
        if not cursor:
            return


def test_page_resumes_only_ready_work_in_due_order(db, queue):
    expired = parked(db, "expired", "ranking", leaseUntil=90, leaseOwner="old",
                     renderPayload="saved", docId="doc", rankingVersion="ranking_v1")
    parked(db, "due", "deferred_budget", nextAttemptAt="1970-01-01T00:01:40Z")
    parked(db, "early", "deferred_budget", nextAttemptAt="1970-01-01T00:01:41Z")
    parked(db, "active", "ranking", leaseUntil=101)
    parked(db, "ready", "waiting_bank")
    parked(db, "missing", "waiting_bank")
    parked(db, "done", "complete")
    lookups = []

    def current(sub):
        lookups.append(sub)
        return "doc" if sub == "ready" else None

    with patch.object(queue[0], "send_message", wraps=queue[0].send_message) as send:
        sweep(db, queue, current)
        assert [json.loads(call.kwargs["MessageBody"])["sub"] for call in send.call_args_list] == [
            "ready", "expired", "due"]
    assert sorted(lookups) == ["missing", "ready"]
    row = read(db, expired)
    assert row["state"] == "pending" and row["renderPayload"] == "saved"
    assert row["leaseGeneration"] == 4 and row["attemptCount"] == 2
    assert "leaseOwner" not in row and "leaseUntil" not in row
    with patch.object(queue[0], "send_message", side_effect=AssertionError("duplicate dispatch")):
        sweep(db, queue, current, page_size=1)


def test_interrupted_recovery_retries_unsent_pending(db, queue):
    key = parked(db, "alice", "waiting_bank")
    with patch.object(queue[0], "send_message", side_effect=TimeoutError), pytest.raises(TimeoutError):
        sweep(db, queue, lambda sub: "doc", page_size=1)
    row = read(db, key)
    assert row["state"] == "pending" and "matchQueueSentAt" not in row
    sweep(db, queue, lambda sub: None, page_size=1)
    assert drain(queue) == [reference("alice")]


def test_stale_recovery_cannot_reopen_a_newer_lease(db, queue):
    key = parked(db, "alice", "waiting_bank")

    def changed_during_read(sub):
        parked(db, sub, "ranking", leaseGeneration=5, leaseUntil=200)
        return "doc"

    sweep(db, queue, changed_during_read)
    assert read(db, key)["state"] == "ranking"
    assert drain(queue) == []


@pytest.mark.parametrize("page_size", [1, 100])
def test_invalid_rows_do_not_block_recovery_or_leak_key(db, queue, capsys, page_size):
    parked(db, "bad", "waiting_bank", workId="wrong-work")
    parked(db, "broken", "waiting_bank", createdAt="wrong-type")
    parked(db, "alice", "waiting_bank")
    sweep(db, queue, lambda sub: "doc", page_size=page_size)
    assert drain(queue) == [reference("alice")]
    events = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
    assert len(events) == 2
    assert all(event["message"] == "matcher_recovery_invalid_row" for event in events)
    # froop_logging envelope, and nothing from the row itself except the hash.
    assert all(event["service"] == "matcher" and "keyHash" in event and "alice" not in json.dumps(event)
               and "wrong-work" not in json.dumps(event) for event in events)
    assert len({event["keyHash"] for event in events}) == 2
