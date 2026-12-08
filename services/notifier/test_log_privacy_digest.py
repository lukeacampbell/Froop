"""OPS-T17 criterion 1 (DEL-TC-11): digest runs log no address, posting text or token, on success or failure."""
import logging

import froop_keys
from froop_logging.testing import EMAIL, POSTING_PHRASE, TOKEN, captured, leaks

from test_digest import ALEX, Secrets, Ses, add_match, env, snapshot  # noqa: F401  (env is a fixture)


def test_ops_t17_criterion_1_digest_success_and_failures_log_no_canary(env, capsys, caplog):  # noqa: F811
    caplog.set_level(logging.INFO)  # botocore DEBUG would echo the test's own fixture writes; Lambda never logs DEBUG
    env["table"].put_item(Item=froop_keys.check_item({**froop_keys.profile(ALEX), "itemType": "Profile", "sub": ALEX,
                                                      "email": EMAIL}))
    canary = {**snapshot(1), "title": POSTING_PHRASE, "company": POSTING_PHRASE, "description": POSTING_PHRASE}
    add_match(env, 1, postingSnapshot=canary)
    env["run"]()
    add_match(env, 2, postingSnapshot=canary)
    env["run"](ses=Ses(error=f"Email address is not verified: {EMAIL} {TOKEN}"))
    add_match(env, 3, postingSnapshot=canary)
    env["run"](secrets=Secrets(None))  # the signing key is missing: those matches fail
    assert env["state"]["logs"]
    assert leaks(captured(env["state"]["logs"], capsys, caplog)) == []
