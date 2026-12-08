"""OPS-T17 criterion 1 (DEL-TC-11 for the Renderer): no resume text, address or token in its logs.

A canary bullet sits in the student's bank and in the render request. The success path, a render
that fails with the canary in its error, a failed Notifier invoke, and a crash in the Lambda entry
point are all checked.
"""
import json
import logging

from froop_logging.testing import EMAIL, RESUME_PHRASE, TOKEN, captured, leaks

import handler
from experience_bank.testing import sample_items, seed_bank
from handler import lambda_handler
from test_handler import ALEX, DOC, Notifier, add_match, env, message  # noqa: F401  (env is a fixture)

CANARY = f"{RESUME_PHRASE} {EMAIL} {TOKEN}"


def test_ops_t17_criterion_1_render_success_and_failures_log_no_canary(env, capsys, caplog, monkeypatch):  # noqa: F811
    caplog.set_level(logging.INFO)  # botocore DEBUG would echo the test's own fixture writes; Lambda never logs DEBUG
    items = sample_items(DOC)
    items[5] = {**items[5], **{k: CANARY for k in ("text", "source") if k in items[5]}}  # the role's first bullet
    seed_bank(env["table"], ALEX, DOC, items=items)
    add_match(env["table"])
    assert env["run"](message(), render_fn=lambda bank, msg: b"%PDF " + CANARY.encode()) == "rendered"

    class FitFailed(Exception):
        reason = "does_not_fit"

    def fail(bank, msg):
        raise FitFailed(f"line too long: {CANARY}")

    add_match(env["table"], generation=2)
    env["run"](message(generation=2, request="req-2"), render_fn=fail)
    add_match(env["table"], generation=3)
    env["run"](message(generation=3, request="req-3"), notifier=Notifier(fail=True))

    def boom(*args, **kwargs):
        raise ValueError(f"Bullet: {CANARY}")
    monkeypatch.setattr(handler, "_from_env", lambda: {})
    monkeypatch.setattr(handler, "process_message", boom)
    body = json.dumps({**message(), "note": CANARY})
    assert lambda_handler({"Records": [{"messageId": "m1", "body": body}]}, None) == {
        "batchItemFailures": [{"itemIdentifier": "m1"}]}
    assert env["logs"]
    assert leaks(captured(env["logs"], capsys, caplog)) == []
