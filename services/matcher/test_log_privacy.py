"""OPS-T17 criterion 1: the Matcher logs no job description, resume text, address or token.

A canary posting goes through the SQS entry point three times: Bedrock (faked) ranks it, rejects
it with the canaries in its prose, and fails with an error that echoes them. A recovery tick runs
after. Everything written to the injected log, stdout, stderr and Python logging is checked.
"""
import json
import logging

from botocore.exceptions import ClientError
from froop_logging.testing import EMAIL, POSTING_PHRASE, RESUME_PHRASE, TOKEN, captured, leaks

from discovery_fanout import fanout_pending_page
from froop_keys import JOBICY_SOURCE_ID, pending_discovery_item, posting
from handler import process_event
from jobicy_postings import _encode
from test_bank_ranking import reply
from test_discovery_fanout import db, subscribe  # noqa: F401  (db is a fixture)
from test_handler import _Context, _config, _ranker
from test_jobicy_postings import NOW, _put_posting
from test_match_dispatch import drain, queue  # noqa: F401  (queue is a fixture)
from test_render_handoff import render_queue  # noqa: F401  (render_queue is a fixture)

CANARY = f"{POSTING_PHRASE} {RESUME_PHRASE} {EMAIL} {TOKEN}"


def canary_posting(db, job_id):
    client, table = db
    _put_posting(client, table, job_id, title=f"{POSTING_PHRASE} Engineer")
    key = f"jobicy.{job_id}"
    pk = posting(key)
    client.update_item(TableName=table, Key=_encode({"PK": pk["PK"], "SK": pk["SK"]}),
                       UpdateExpression="SET description = :d, company = :c",
                       ExpressionAttributeValues=_encode({":d": f"<p>{CANARY}</p>", ":c": f"{POSTING_PHRASE} Inc"}))
    client.put_item(TableName=table, Item=_encode(dict(pending_discovery_item(JOBICY_SOURCE_ID, key),
                                                       itemType="PendingDiscovery", postingKey=key, createdAt=NOW)))
    return key


def prose(**args):
    return {"stopReason": "end_turn", "output": {"message": {"content": [{"text": f"Sure! {CANARY}"}]}}}


def throttled(**args):
    raise ClientError({"Error": {"Code": "ThrottlingException", "Message": f"Too many tokens: {CANARY}"}}, "Converse")


def test_ops_t17_criterion_1_matcher_success_and_failures_log_no_canary(  # noqa: F811
        db, queue, render_queue, capsys, caplog):
    caplog.set_level(logging.INFO)  # botocore DEBUG would echo request bodies; Lambda never logs DEBUG
    subscribe(db, "alice")
    ranker, bank = _ranker(db)
    config = _config(db[1], queue[1], render_queue[1])
    lines = []
    for job_id, converse in ((101, reply), (102, prose), (103, throttled)):
        key = canary_posting(db, job_id)
        fanout_pending_page(*db, key, sqs=queue[0], queue_url=queue[1], clock=lambda: NOW)
        ranker.bedrock.converse.side_effect = converse
        records = [{"messageId": f"m{job_id}", "body": json.dumps(body)} for body in drain(queue)]
        assert records
        process_event({"Records": records}, _Context(), config=config, dynamo=db[0], sqs=queue[0], bank=bank,
                      ranker=ranker, clock=lambda: NOW, log=lines.append, emit=lines.append)
    process_event({"schemaVersion": 1, "task": "matcher_recovery"}, _Context(), config=config, dynamo=db[0],
                  sqs=queue[0], bank=bank, ranker=ranker, clock=lambda: NOW, log=lines.append, emit=lines.append)
    out = captured(lines, capsys, caplog)
    assert any("invalid_ranking" in line for line in out)
    assert leaks(out) == []
