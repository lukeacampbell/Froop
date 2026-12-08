"""JDM-T09: regeneration commands, offline (moto). One test per acceptance criterion, plus the
DB-AP16 retry path: an API send failure and a lost acknowledgement for the same command.

The API's writes (WEB-T10) are reproduced here from DB-I04 amendment A, field for field, because
another area's code is never imported: `api_upload_command` and `api_match_command` write exactly
what `services/api/froop_api/regeneration.py` writes.
"""
import json
from unittest.mock import patch

import boto3
import pytest

from experience_bank.testing import seed_bank, seed_upload
from froop_keys import (JOBICY_SOURCE_ID, match, match_regeneration_work_id, posting, regeneration_request,
                        subscription, work)
from handler import MatcherConfig, process_event
from jobicy_postings import _encode
from match_dispatch import recover_pending_page
from rank_work import MatcherRanker
from regeneration import UPLOAD_NOT_COMPLETED_SECONDS, process_upload_command
from test_bank_ranking import BANK
from test_discovery_fanout import JOB, db, read, run, subscribe  # noqa: F401 - db is a fixture
from test_handler import _Context
from test_jobicy_postings import NOW, _put_posting
from test_lexical_ranking import _lexical_ranker
from test_match_dispatch import drain, queue  # noqa: F401 - queue is a fixture
from test_render_handoff import _raw_bodies, render_queue  # noqa: F401 - render_queue is a fixture

KEY = "10000000-0000-4000-8000-000000000001"
KEY2 = "10000000-0000-4000-8000-000000000002"


# --- The API's writes (WEB-T10, DB-I04 amendment A) -----------------------------------------

def api_upload_command(db, sub, doc_id, now=NOW):
    work_id = f"regen-upload:{doc_id}"
    item = dict(work(sub, work_id), itemType="Work", workType="upload_regenerate", workId=work_id,
                requestId=work_id, targetDocId=doc_id, reason="regenerate", state="pending",
                requestedAt=now, createdAt=now, attemptCount=0, leaseGeneration=0)
    db[0].put_item(TableName=db[1], Item=_encode(item), ConditionExpression="attribute_not_exists(PK)")
    return work_id


def api_match_command(db, sub, posting_key, request_id, now=NOW):
    current = read(db, match(sub, posting_key))
    old = int(current.get("generation", 1))
    work_id = match_regeneration_work_id(request_id, posting_key)
    db[0].transact_write_items(TransactItems=[
        {"Put": {"TableName": db[1], "ConditionExpression": "attribute_not_exists(SK)", "Item": _encode(dict(
            regeneration_request(sub, request_id), itemType="RegenerationRequest", postingKey=posting_key,
            workId=work_id, createdAt=now))}},
        {"Put": {"TableName": db[1], "ConditionExpression": "attribute_not_exists(SK)", "Item": _encode(dict(
            work(sub, work_id), itemType="Work", workType="per_match_regenerate", workId=work_id,
            requestId=request_id, postingKey=posting_key, generation=old + 1, reason="regenerate",
            state="pending", requestedAt=now, createdAt=now, attemptCount=0, leaseGeneration=0))}},
        {"Update": {"TableName": db[1], "Key": _encode(match(sub, posting_key)),
                    "UpdateExpression": ("SET activeRegenerationRequestId = :rid, generation = :gen, "
                                         "activeRegenerationGeneration = :gen"),
                    "ConditionExpression": ("attribute_exists(PK) AND attribute_not_exists(activeRegenerationRequestId) "
                                            "AND (attribute_not_exists(renderStatus) OR renderStatus <> :pending) "
                                            "AND generation = :old"),
                    "ExpressionAttributeValues": _encode({":rid": request_id, ":gen": old + 1,
                                                          ":pending": "pending", ":old": old})}},
    ])
    return work_id


def ref(sub, work_id):
    return json.dumps({"schemaVersion": 1, "sub": sub, "workId": work_id})


# --- Scenario helpers -------------------------------------------------------------------

@pytest.fixture
def world(db, queue, render_queue):
    """Alice has one rendered daily match for JOB, made by the real new-match pipeline."""
    subscribe(db, "alice", deliveryMode="daily")
    run(db, sqs=queue[0], queue_url=queue[1])
    ranker, bank, *_ = _lexical_ranker(db)
    bank.clock = lambda: NOW  # upload expiry and parse timeouts use the package clock
    config = MatcherConfig(table_name=db[1], match_queue_url=queue[1], render_queue_url=render_queue[1],
                           model_id="fixture", ranker="lexical", regen_wait_seconds=0)
    w = World(db, queue, render_queue, ranker, bank, config)
    assert w.deliver(drain(queue)) == {"batchItemFailures": []}
    assert len(_raw_bodies(render_queue)) == 1
    w.rendered("alice", JOB)  # the Renderer's write (DEL-017) once the first PDF is stored
    return w


class World:
    def __init__(self, db, queue, render_queue, ranker, bank, config):
        self.db, self.queue, self.render_queue = db, queue, render_queue
        self.ranker, self.bank, self.config = ranker, bank, config
        self.table = boto3.resource("dynamodb", region_name="us-east-1").Table(db[1])

    def deliver(self, messages, clock=lambda: NOW):
        records = [{"messageId": f"m{i}", "body": m if isinstance(m, str) else json.dumps(m)}
                   for i, m in enumerate(messages)]
        return process_event({"Records": records}, _Context(), config=self.config, dynamo=self.db[0],
                             sqs=self.queue[0], bank=self.bank, ranker=self.ranker, clock=clock,
                             log=lambda _: None, emit=lambda _: None)

    def drain_all(self):
        out = []
        while batch := drain(self.queue):
            out += batch
        return out

    def renders(self):
        return [json.loads(b) for b in _raw_bodies(self.render_queue)]

    def rendered(self, sub, posting_key):
        self.db[0].update_item(TableName=self.db[1], Key=_encode(match(sub, posting_key)),
                               UpdateExpression="SET renderStatus = :r", ExpressionAttributeValues=_encode({":r": "rendered"}))

    def add_match(self, sub, job_id, *, applied=False, **posting_fields):
        _put_posting(self.db[0], self.db[1], job_id, **posting_fields)
        key = f"jobicy.{job_id}"
        original = read(self.db, match(sub, JOB))
        item = {k: v for k, v in original.items() if not k.startswith("GSI")}
        item.update(match(sub, key), postingKey=key, generation=1, renderStatus="rendered")
        if applied:
            item["appliedAt"] = "2025-12-03T00:00:00Z"
        self.db[0].put_item(TableName=self.db[1], Item=_encode(item))
        return key

    def upload(self, doc_id, **kwargs):
        return process_upload_command(self.db[0], self.db[1], self.bank, *self.queue, "alice",
                                      read(self.db, work("alice", f"regen-upload:{doc_id}")),
                                      clock=kwargs.pop("clock", lambda: NOW), wait_seconds=0, **kwargs)


def _held(w, posting_key=JOB):
    row = read(w.db, match("alice", posting_key))
    return row.get("activeRegenerationRequestId"), row.get("activeRegenerationGeneration")


# --- Criterion 1 ------------------------------------------------------------------------

def test_jdm_t09_criterion_1_upload_waits_for_its_own_successful_bank_then_selects_active_unapplied_matches(world):
    w = world
    active = w.add_match("alice", 4)
    applied = w.add_match("alice", 3, applied=True)
    expired = w.add_match("alice", 2, expires_at=NOW - 1)
    seed_upload(w.table, "alice", "doc2", "awaiting_file", upload_expires_at=NOW + 900)
    parent = api_upload_command(w.db, "alice", "doc2")

    # Still parsing: nothing is admitted, and the command asks to be looked at again.
    assert w.deliver([ref("alice", parent)]) == {"batchItemFailures": []}
    assert read(w.db, work("alice", parent))["state"] == "pending"
    assert read(w.db, match("alice", JOB)).get("activeRegenerationRequestId") is None
    assert w.drain_all() == [json.loads(ref("alice", parent))]

    # The upload parses and becomes current: one child per active, unexpired, unapplied match.
    seed_bank(w.table, "alice", "doc2", items=[])
    assert w.deliver([ref("alice", parent)]) == {"batchItemFailures": []}
    assert read(w.db, work("alice", parent))["state"] == "complete"
    children = {m["workId"] for m in w.drain_all()}
    assert children == {match_regeneration_work_id(parent, JOB), match_regeneration_work_id(parent, active)}
    for key in (JOB, active):
        row = read(w.db, match("alice", key))
        assert (row["activeRegenerationRequestId"], row["activeRegenerationGeneration"], row["generation"]) == (
            parent, 2, 2)
        child = read(w.db, work("alice", match_regeneration_work_id(parent, key)))
        assert (child["workType"], child["parentRequestId"], child["targetDocId"], child["generation"]) == (
            "per_match_regenerate", parent, "doc2", 2)
    for key in (applied, expired):
        assert read(w.db, match("alice", key)).get("activeRegenerationRequestId") is None


@pytest.mark.parametrize("status,current,code", [
    ("failed", False, "upload_failed"),
    ("expired", False, "upload_expired"),
    ("parsed", False, "upload_superseded"),
])
def test_jdm_t09_criterion_1_a_failed_expired_or_superseded_upload_never_regenerates(world, status, current, code):
    w = world
    if status == "expired":
        seed_upload(w.table, "alice", "doc2", "awaiting_file", upload_expires_at=NOW - 1)
    else:
        seed_bank(w.table, "alice", "doc2", items=[], current=current, status=status)
    parent = api_upload_command(w.db, "alice", "doc2")
    assert w.upload("doc2") == code
    row = read(w.db, work("alice", parent))
    assert (row["state"], row["errorCode"]) == ("failed", code)
    assert read(w.db, match("alice", JOB)).get("activeRegenerationRequestId") is None


def test_jdm_t09_criterion_1_an_upload_that_never_completes_fails_after_24_hours(world):
    w = world
    seed_upload(w.table, "alice", "doc2", "pending", pending_since=NOW)
    w.bank.pending_timeout = 10 ** 9  # still "pending" in the package's view
    parent = api_upload_command(w.db, "alice", "doc2")
    assert w.upload("doc2", clock=lambda: NOW + UPLOAD_NOT_COMPLETED_SECONDS - 1) == "waiting_upload"
    assert w.upload("doc2", clock=lambda: NOW + UPLOAD_NOT_COMPLETED_SECONDS) == "upload_not_completed"
    assert read(w.db, work("alice", parent))["errorCode"] == "upload_not_completed"


def test_jdm_t09_criterion_1_fanout_resumes_from_its_saved_cursor_and_never_skips_a_page(world):
    w = world
    keys = [JOB] + [w.add_match("alice", n) for n in (5, 6, 7)]
    seed_bank(w.table, "alice", "doc2", items=[])
    parent = api_upload_command(w.db, "alice", "doc2")
    real_query, calls = w.db[0].query, []

    def crash_on_third_page(**kwargs):
        calls.append(kwargs.get("ExclusiveStartKey"))
        if len(calls) == 3:
            raise TimeoutError("Lambda timed out")
        return real_query(**kwargs)

    with patch.object(w.db[0], "query", side_effect=crash_on_third_page), pytest.raises(TimeoutError):
        w.upload("doc2", page_size=1)
    saved = read(w.db, work("alice", parent))
    assert saved["state"] == "pending" and saved["fanoutCursor"]["SK"].startswith("MATCH#")
    assert w.upload("doc2", page_size=1) == "complete"
    for key in keys:
        assert read(w.db, work("alice", match_regeneration_work_id(parent, key)))["generation"] == 2
    assert "fanoutCursor" not in read(w.db, work("alice", parent))


# --- Criterion 2 ------------------------------------------------------------------------

def test_jdm_t09_criterion_2_per_match_uses_the_retained_snapshot_when_the_posting_is_gone(world):
    w = world
    w.db[0].delete_item(TableName=w.db[1], Key=_encode(posting(JOB)))
    sub_key = subscription("alice", JOBICY_SOURCE_ID)
    w.db[0].delete_item(TableName=w.db[1], Key=_encode({k: sub_key[k] for k in ("PK", "SK")}))  # unsubscribed too
    seed_bank(w.table, "alice", "doc2", items=None)  # a newer bank, also current
    work_id = api_match_command(w.db, "alice", JOB, KEY)
    assert w.deliver([ref("alice", work_id)]) == {"batchItemFailures": []}
    payload, = w.renders()
    assert (payload["reason"], payload["requestId"], payload["generation"], payload["docId"]) == (
        "regenerate", KEY, 2, "doc2")
    assert read(w.db, work("alice", work_id))["state"] == "complete"
    assert _held(w, JOB) == (None, None)  # final: released
    assert read(w.db, match("alice", JOB))["generation"] == 2


def test_jdm_t09_criterion_2_a_command_for_someone_elses_match_does_nothing(world):
    w = world
    # A forged command under bob's own partition: bob holds no match, so nothing is regenerated.
    forged = match_regeneration_work_id(KEY, JOB)
    w.db[0].put_item(TableName=w.db[1], Item=_encode(dict(
        work("bob", forged), itemType="Work", workType="per_match_regenerate", workId=forged, requestId=KEY,
        postingKey=JOB, generation=2, reason="regenerate", state="pending", requestedAt=NOW, createdAt=NOW,
        attemptCount=0, leaseGeneration=0)))
    # And a reference naming alice's work that doesn't exist.
    assert w.deliver([ref("bob", forged), ref("alice", forged)]) == {"batchItemFailures": []}
    row = read(w.db, work("bob", forged))
    assert (row["state"], row["errorCode"]) == ("failed", "regeneration_released")
    assert w.renders() == []
    assert read(w.db, match("alice", JOB))["generation"] == 1


def test_jdm_t09_criterion_2_a_child_of_an_upload_replaced_again_is_skipped_and_released(world):
    w = world
    seed_bank(w.table, "alice", "doc2", items=[])
    parent = api_upload_command(w.db, "alice", "doc2")
    assert w.upload("doc2") == "complete"
    seed_bank(w.table, "alice", "doc3", items=[])  # replaced again before the child ran
    assert w.deliver(w.drain_all()) == {"batchItemFailures": []}
    child = read(w.db, work("alice", match_regeneration_work_id(parent, JOB)))
    assert (child["state"], child["errorCode"]) == ("failed", "upload_superseded")
    assert w.renders() == [] and _held(w, JOB) == (None, None)


# --- Criterion 3 ------------------------------------------------------------------------

def test_jdm_t09_criterion_3_retries_make_one_operation_and_new_requests_raise_the_generation(world):
    w = world
    first = api_match_command(w.db, "alice", JOB, KEY)
    assert w.deliver([ref("alice", first)] * 2) == {"batchItemFailures": []}
    assert w.deliver([ref("alice", first)]) == {"batchItemFailures": []}  # a late redelivery
    assert [p["generation"] for p in w.renders()] == [2]
    w.rendered("alice", JOB)
    second = api_match_command(w.db, "alice", JOB, KEY2)
    assert w.deliver([ref("alice", second)]) == {"batchItemFailures": []}
    assert [(p["requestId"], p["generation"]) for p in w.renders()] == [(KEY2, 3)]

    # An upload command replayed after it finished admits nothing new.
    seed_bank(w.table, "alice", "doc2", items=[])
    w.rendered("alice", JOB)
    api_upload_command(w.db, "alice", "doc2")
    assert w.upload("doc2") == "complete"
    assert w.upload("doc2") == "not_pending"
    assert read(w.db, match("alice", JOB))["generation"] == 4


def test_jdm_t09_criterion_3_exhausted_attempts_end_the_command_and_release_the_match(world):
    w = world
    work_id = api_match_command(w.db, "alice", JOB, KEY)
    w.db[0].update_item(TableName=w.db[1], Key=_encode(work("alice", work_id)),
                        UpdateExpression="SET attemptCount = :n", ExpressionAttributeValues=_encode({":n": 2}))
    assert w.deliver([ref("alice", work_id)]) == {"batchItemFailures": []}
    row = read(w.db, work("alice", work_id))
    assert (row["state"], row["errorCode"]) == ("failed", "attempts_exhausted")
    assert _held(w, JOB) == (None, None)


def test_jdm_t09_criterion_3_a_pending_render_handoff_does_not_release_the_match(world):
    w = world
    work_id = api_match_command(w.db, "alice", JOB, KEY)
    with patch.object(w.queue[0], "send_message", side_effect=TimeoutError("render queue down")):
        assert w.deliver([ref("alice", work_id)])["batchItemFailures"]
    assert read(w.db, work("alice", work_id))["state"] == "render_pending"
    assert _held(w, JOB) == (KEY, 2)
    # The recovery sweep delivers the stored payload, and only then is the match released.
    assert process_event({"schemaVersion": 1, "task": "matcher_recovery"}, _Context(), config=w.config,
                         dynamo=w.db[0], sqs=w.queue[0], bank=w.bank, ranker=w.ranker, clock=lambda: NOW,
                         log=lambda _: None, emit=lambda _: None)["status"] == "complete"
    assert [p["generation"] for p in w.renders()] == [2]
    assert _held(w, JOB) == (None, None)


# --- Criterion 4 ------------------------------------------------------------------------

def test_jdm_t09_criterion_4_no_new_digest_mark_or_email_and_previous_pdfs_kept(world):
    w = world
    before = read(w.db, match("alice", JOB))
    assert before["GSI2PK"].startswith("DIGEST#daily#")
    work_id = api_match_command(w.db, "alice", JOB, KEY)
    assert w.deliver([ref("alice", work_id)]) == {"batchItemFailures": []}
    after = read(w.db, match("alice", JOB))
    unchanged = {k: v for k, v in before.items() if k != "generation"}
    assert {k: after[k] for k in unchanged} == unchanged  # same digest mark, delivery mode, render fields
    assert after["generation"] == 2
    payload, = w.renders()
    # reason=regenerate is what tells delivery to send no email (DEL-008); a new generation is a
    # new PDF key, so the generation-1 PDF is kept (DEL-009).
    assert (payload["reason"], payload["generation"]) == ("regenerate", 2)


# --- DB-AP16 retry path -----------------------------------------------------------------

def _recover(w):
    cursor = None
    while True:
        cursor = recover_pending_page(*w.db, *w.queue, cursor=cursor, page_size=100,
                                      current_doc_id=w.bank.current_doc_id, clock=lambda: NOW)
        if cursor is None:
            return


@pytest.mark.parametrize("kind", ["per_match", "upload"])
def test_jdm_t09_api_send_failure_is_recovered_with_the_same_reference_once(world, kind):
    w = world
    if kind == "upload":
        seed_bank(w.table, "alice", "doc2", items=[])
        work_id = api_upload_command(w.db, "alice", "doc2")
    else:
        work_id = api_match_command(w.db, "alice", JOB, KEY)
    # The API's send failed: the command is pending with no matchQueueSentAt.
    _recover(w)
    assert w.drain_all() == [json.loads(ref("alice", work_id))]
    assert read(w.db, work("alice", work_id))["matchQueueSentAt"] == NOW
    _recover(w)
    assert w.drain_all() == []


def test_jdm_t09_lost_acknowledgement_sends_twice_but_regenerates_once(world):
    w = world
    work_id = api_match_command(w.db, "alice", JOB, KEY)
    api_sent = ref("alice", work_id)  # SQS took it, but the API's stamp was lost
    _recover(w)
    resent, = w.drain_all()
    assert json.loads(api_sent) == resent
    assert w.deliver([api_sent, resent]) == {"batchItemFailures": []}
    assert [p["generation"] for p in w.renders()] == [2]


def test_jdm_t09_an_expired_regeneration_lease_returns_to_pending_and_is_resent(world):
    w = world
    work_id = api_match_command(w.db, "alice", JOB, KEY)
    w.db[0].update_item(TableName=w.db[1], Key=_encode(work("alice", work_id)),
                        UpdateExpression="SET #s = :r, leaseUntil = :t, matchQueueSentAt = :t, leaseOwner = :o",
                        ExpressionAttributeNames={"#s": "state"},
                        ExpressionAttributeValues=_encode({":r": "ranking", ":t": NOW - 1, ":o": "crashed"}))
    _recover(w)
    row = read(w.db, work("alice", work_id))
    assert row["state"] == "pending" and row["matchQueueSentAt"] == NOW  # cleared, then stamped by the resend
    assert w.drain_all() == [json.loads(ref("alice", work_id))]


def test_jdm_t09_bedrock_regeneration_reserves_like_new_match_work(world):
    """The ranker mode is honoured: in Bedrock mode a regeneration reserves budget before calling."""
    w = world
    assert isinstance(w.ranker, MatcherRanker) and w.ranker.ranker_mode == "lexical"
    w.ranker.ranker_mode = "bedrock"
    w.ranker.budget.estimate_micro_usd.return_value = 10
    w.ranker.budget.reserve.return_value = {"status": "deferred", "nextAttemptAt": "2030-01-01T00:00:00Z"}
    w.ranker.bedrock.count_tokens.return_value = {"inputTokens": 10}
    work_id = api_match_command(w.db, "alice", JOB, KEY)
    assert w.deliver([ref("alice", work_id)]) == {"batchItemFailures": []}
    row = read(w.db, work("alice", work_id))
    assert (row["state"], row["errorCode"]) == ("deferred_budget", "spend_cap")
    w.ranker.bedrock.converse.assert_not_called()
    assert _held(w, JOB) == (KEY, 2)  # a wait, not a final state: still held


def test_jdm_t09_unknown_or_malformed_commands_are_individual_failures(world):
    w = world
    bad = match_regeneration_work_id(KEY, JOB)
    w.db[0].put_item(TableName=w.db[1], Item=_encode(dict(
        work("alice", bad), itemType="Work", workType="per_match_regenerate", workId=bad,
        requestId=KEY2, postingKey=JOB, state="pending")))
    result = w.deliver([ref("alice", bad)])
    assert result == {"batchItemFailures": [{"itemIdentifier": "m0"}]}
    assert read(w.db, match("alice", JOB))["generation"] == 1
