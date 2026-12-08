"""OPS-T17 criterion 1 (DEL-TC-11): instant emails log no address, posting text, resume text or token.

The canary address is the student's Profile address, the posting canary is in the match's snapshot,
and SES failures echo the address and a token back, as SES rejections do.
"""
import logging

import froop_keys
from froop_logging.testing import EMAIL, POSTING_PHRASE, RESUME_PHRASE, TOKEN, captured, leaks

from test_instant import ALEX, SNAPSHOT, RecordingSes, add_match, env  # noqa: F401  (env is a fixture)


def canary_profile(env):  # noqa: F811
    env["table"].put_item(Item=froop_keys.check_item({**froop_keys.profile(ALEX), "itemType": "Profile", "sub": ALEX,
                                                      "email": EMAIL}))


def test_ops_t17_criterion_1_instant_success_and_failures_log_no_canary(env, capsys, caplog):  # noqa: F811
    caplog.set_level(logging.INFO)  # botocore DEBUG would echo the test's own fixture writes; Lambda never logs DEBUG
    canary_profile(env)
    snapshot = {**SNAPSHOT, "title": POSTING_PHRASE, "company": POSTING_PHRASE,
                "description": f"{POSTING_PHRASE} {RESUME_PHRASE}"}
    add_match(env, postingSnapshot=snapshot)
    assert env["run"]()[0] == "sent"

    for error in (f"Email address is not verified. The following identities failed the check: {EMAIL}",
                  f"Throttled {TOKEN} for {EMAIL}"):
        add_match(env, postingSnapshot=snapshot)
        env["run"](ses=RecordingSes(env["ses_client"], error=error))
    env["table"].delete_item(Key=froop_keys.profile(ALEX))
    add_match(env, postingSnapshot=snapshot)
    env["run"]()
    assert env["logs"]
    assert leaks(captured(env["logs"], capsys, caplog)) == []
