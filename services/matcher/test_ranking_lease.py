"""Offline tests for admission, takeover and fenced ranking writes."""
import json
from unittest.mock import patch

from botocore.exceptions import ClientError
import pytest

from froop_keys import work
from jobicy_postings import _encode
from ranking_lease import RetryClaim, claim_match_message, process_match_batch
from test_discovery_fanout import db, JOB, read, run, subscribe
from test_match_dispatch import drain, queue, sweep


@pytest.fixture
def body(db, queue):
    subscribe(db, "alice")
    run(db, sqs=queue[0], queue_url=queue[1])
    return json.dumps(drain(queue)[0])


def claim(db, body, now):
    return claim_match_message(*db, body, clock=lambda: now, lease_seconds=30, max_attempts=2)


def save_result(db, lease, now):
    guard = lease.write_guard(db[1], clock=lambda: now)
    guard["ExpressionAttributeValues"][":result"] = {"S": "test-result"}
    db[0].transact_write_items(TransactItems=[{"Update": {
        **guard, "UpdateExpression": "SET rankingVersion = :result"}}])


def test_duplicate_then_expiry_and_stale_worker_fencing(db, body):
    first = claim(db, body, 100)
    with pytest.raises(RetryClaim):
        claim(db, body, 129)
    key = work("alice", "new:" + JOB)
    assert read(db, key)["attemptCount"] == 1
    with pytest.raises(ClientError):
        save_result(db, first, 130)
    second = claim(db, body, 130)
    assert second.owner != first.owner
    assert second.lease_generation == first.lease_generation + 1
    with pytest.raises(ClientError):
        save_result(db, first, 131)
    save_result(db, second, 131)
    assert read(db, key)["attemptCount"] == 2
    assert claim(db, body, 160) is None
    row = read(db, key)
    assert (row["state"], row["errorCode"]) == ("failed", "attempts_exhausted")
    assert claim(db, body, 200) is None


def test_scheduled_recovery_preserves_attempt_limit_and_fences_old_owner(db, body, queue):
    first = claim(db, body, 10)
    second = claim(db, body, 40)
    assert second.lease_generation > first.lease_generation
    sweep(db, queue, lambda sub: None)
    with pytest.raises(ClientError):
        save_result(db, second, 100)
    recovered = drain(queue)
    assert recovered == [json.loads(body)]
    assert claim(db, json.dumps(recovered[0]), 100) is None
    row = read(db, work("alice", "new:" + JOB))
    assert row["state"] == "failed" and row["errorCode"] == "attempts_exhausted"


def test_competing_readers_cannot_both_acquire(db, body):
    # Interleave two callers after both can see the same pending row.
    client, _ = db
    write = client.transact_write_items
    winners = []

    def interleave(**kwargs):
        with patch.object(client, "transact_write_items", side_effect=write):
            winners.append(claim(db, body, 100))
        return write(**kwargs)

    with patch.object(client, "transact_write_items", side_effect=interleave), pytest.raises(RetryClaim):
        claim(db, body, 100)
    assert len(winners) == 1 and winners[0].lease_generation == 1


def test_unsubscribe_during_claim_fails_closed(db, body):
    client, table = db
    write = client.transact_write_items

    def unsubscribe(**kwargs):
        member_key = kwargs["TransactItems"][0]["ConditionCheck"]["Key"]
        client.delete_item(TableName=table, Key=member_key)
        return write(**kwargs)

    with patch.object(client, "transact_write_items", side_effect=unsubscribe), pytest.raises(RetryClaim):
        claim(db, body, 100)
    assert claim(db, body, 101) is None
    row = read(db, work("alice", "new:" + JOB))
    assert (row["errorCode"], row["attemptCount"]) == ("unsubscribed", 0)


def test_uncertain_claim_never_starts_ranker_and_retry_can_take_over(db, body):
    client, table = db
    write = client.transact_write_items
    invoked = []
    event = {"Records": [{"messageId": "delivery", "body": body}]}

    def lost(**kwargs):
        write(**kwargs)
        raise TimeoutError()

    def process(now):
        def rank(lease):
            invoked.append(lease)
            guard = lease.write_guard(table, clock=lambda: now)
            guard["ExpressionAttributeValues"][":next"] = {"S": "waiting_bank"}
            client.update_item(**guard, UpdateExpression="SET #state = :next REMOVE leaseOwner, leaseUntil")

        return process_match_batch(client, table, event, rank, clock=lambda: now,
                                   lease_seconds=30, max_attempts=2)
    failure = {"batchItemFailures": [{"itemIdentifier": "delivery"}]}
    with patch.object(client, "transact_write_items", side_effect=lost):
        assert process(100) == failure
    assert process(115) == failure and not invoked
    assert process(130) == {"batchItemFailures": []}
    assert len(invoked) == 1 and invoked[0].lease_generation == 2


def test_batch_handles_terminal_missing_and_malformed_references_independently(db, body):
    client, table = db
    client.update_item(TableName=table, Key=_encode(work("alice", "new:" + JOB)),
                       UpdateExpression="SET #s = :s", ExpressionAttributeNames={"#s": "state"},
                       ExpressionAttributeValues=_encode({":s": "render_pending"}))
    messages = [body, json.dumps({**json.loads(body), "sub": "missing"}),
                json.dumps({**json.loads(body), "schemaVersion": True})]
    invoked = []
    event = {"Records": [{"messageId": str(i), "body": msg} for i, msg in enumerate(messages)]}
    assert process_match_batch(client, table, event, invoked.append, lease_seconds=30, max_attempts=2) == {
        "batchItemFailures": [{"itemIdentifier": "2"}]}
    assert invoked == []

def test_no_durable_outcome_keeps_delivery_retryable(db, body):
    event = {"Records": [{"messageId": "a", "body": body}]}
    result = process_match_batch(*db, event, lambda lease: None, lease_seconds=30, max_attempts=2)
    assert result == {"batchItemFailures": [{"itemIdentifier": "a"}]}


def test_record_failure_logs_only_safe_fields(db, body, capsys):
    event = {"Records": [{"messageId": "delivery", "body": body}]}
    err = ClientError({"Error": {"Code": "ThrottlingException", "Message": "private text"}}, "TransactWriteItems")
    with patch.object(db[0], "transact_write_items", side_effect=err):
        process_match_batch(*db, event, lambda _: None, clock=lambda: 100, lease_seconds=30, max_attempts=2)
    out = json.loads(capsys.readouterr().out)
    assert (out["message"], out["level"], out["service"]) == ("matcher_record_failed", "ERROR", "matcher")
    assert (out["messageId"], out["errorType"], out["awsErrorCode"]) == ("delivery", "ClientError", "ThrottlingException")
    assert "private text" not in json.dumps(out) and out["errorAt"]  # file:line, never the message


# JDM-T09 replaced the interim per-match behaviour (leave pending) with real processing:
# see test_regeneration.py. Without an upload processor, an upload command still stays pending.
@pytest.mark.parametrize("kind,fields,ident", [
    ("upload_regenerate", {"targetDocId": "doc"}, "regen-upload:doc"),
])
def test_regeneration_reference_preserves_durable_command(db, kind, fields, ident):
    key = work("alice", ident)
    command = {**key, **fields, "itemType": "Work", "workType": kind, "state": "pending"}
    db[0].put_item(TableName=db[1], Item=_encode(command))
    body = json.dumps({"schemaVersion": 1, "sub": "alice", "workId": ident})
    event = {"Records": [{"messageId": "regen", "body": body}]}
    assert process_match_batch(*db, event, lambda _: pytest.fail("new-match ranker called"),
                               lease_seconds=30, max_attempts=2) == {"batchItemFailures": []}
    assert read(db, key) == command
