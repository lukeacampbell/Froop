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
