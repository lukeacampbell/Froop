"""WEB-T01: one test class per acceptance criterion.

Every request goes through the real Lambda entry point (`handler.handler`) as an
API Gateway HTTP API (payload 2.0) event, so the tests cover the same path a
deployed request takes, including how the authorizer's claims arrive.
"""
import json
import os
import sys
import logging
import unittest
from unittest.mock import patch

from froop_api import routes
from handler import handler

# Keep test output readable. `assertLogs` still captures every record.
logging.getLogger("froop.api").handlers = [logging.NullHandler()]

SUB = "11111111-2222-3333-4444-555555555555"
OTHER_SUB = "99999999-8888-7777-6666-000000000000"

# (method, path, valid JSON body or None) for every signed-in route.
ROUTES = [
    ("GET", "/me", None),
    (
        "PUT",
        "/me",
        {"deliveryMode": "daily", "titleIncludes": ["intern"], "titleExcludes": [], "locationIncludes": []},
    ),
    ("POST", "/uploads", {"regenerate": True}),
    ("GET", "/experience", None),
    ("DELETE", "/experience", None),
    ("GET", "/sources", None),
    ("POST", "/subscriptions/jobicy.engineering", None),
    ("DELETE", "/subscriptions/jobicy.engineering", None),
    ("GET", "/matches", None),
    ("GET", "/matches/jobicy.123", None),
    ("PUT", "/matches/jobicy.123/applied", None),
    ("DELETE", "/matches/jobicy.123/applied", None),
    ("POST", "/matches/jobicy.123/regenerate", None),
]


def invoke(method, path, *, sub=None, body=None, query="", headers=None, raw_body=None):
    """Send one API Gateway payload-2.0 event through the Lambda handler."""
    all_headers = {"content-type": "application/json", "host": "api.test"}
    all_headers.update({k.lower(): v for k, v in (headers or {}).items()})
    request_context = {
        "accountId": "000000000000",
        "apiId": "test",
        "domainName": "api.test",
        "http": {
            "method": method,
            "path": path,
            "protocol": "HTTP/1.1",
            "sourceIp": "127.0.0.1",
            "userAgent": "unittest",
        },
        "requestId": "test-request",
        "routeKey": "$default",
        "stage": "$default",
        "timeEpoch": 0,
    }
    if sub is not None:
        request_context["authorizer"] = {"jwt": {"claims": {"sub": sub}, "scopes": []}}
    if raw_body is None and body is not None:
        raw_body = json.dumps(body)
    event = {
        "version": "2.0",
        "routeKey": "$default",
        "rawPath": path,
        "rawQueryString": query,
        "headers": all_headers,
        "requestContext": request_context,
        "body": raw_body,
        "isBase64Encoded": False,
    }
    result = handler(event, object())
    payload = json.loads(result["body"]) if result.get("body") else None
    return result["statusCode"], payload


def assert_error_shape(test, payload):
    test.assertEqual(list(payload), ["error"])
    test.assertEqual(sorted(payload["error"]), ["code", "message"])
    test.assertIsInstance(payload["error"]["code"], str)
    test.assertIsInstance(payload["error"]["message"], str)


class Criterion1Health(unittest.TestCase):
    def test_health_needs_no_token(self):
        status, payload = invoke("GET", "/health")
        self.assertEqual(status, 200)
        self.assertEqual(payload, {"status": "ok"})

    def test_health_reads_nothing(self):
        # The service holds no AWS client at all, so there is nothing to read with.
        invoke("GET", "/health")
        self.assertNotIn("boto3", sys.modules)
        self.assertNotIn("botocore", sys.modules)


class Criterion2RoutesAndSignIn(unittest.TestCase):
    def test_every_route_exists(self):
        for method, path, body in ROUTES:
            with self.subTest(route=f"{method} {path}"):
                status, payload = invoke(method, path, sub=SUB, body=body)
                # 501 means "registered, handler not built yet". 404 would mean missing.
                self.assertEqual(status, 501)
                self.assertEqual(payload["error"]["code"], "not_implemented")

    def test_without_claims_is_401_and_handler_does_not_run(self):
        for method, path, body in ROUTES:
            with self.subTest(route=f"{method} {path}"):
                with patch.object(routes, "not_built") as handler_body:
                    status, payload = invoke(method, path, body=body)
                self.assertEqual(status, 401)
                self.assertEqual(payload["error"]["code"], "unauthorized")
                handler_body.assert_not_called()

    def test_sign_in_is_checked_before_the_body_is_read(self):
        cases = [
            ("PUT", "/me", "{not json"),
            ("PUT", "/me", json.dumps({"unknown": 1})),
            ("POST", "/uploads", json.dumps({"regenerate": "not a boolean"})),
        ]
        for method, path, raw_body in cases:
            with self.subTest(route=f"{method} {path}", body=raw_body):
                status, payload = invoke(method, path, raw_body=raw_body)
                self.assertEqual(status, 401)
                self.assertEqual(payload["error"]["code"], "unauthorized")

    def test_preflight_needs_no_sign_in_and_reveals_nothing(self):
        # A browser's CORS preflight carries no token (WEB-T03).
        for path in ["/me", "/matches/jobicy.123/regenerate", "/no-such-endpoint"]:
            with self.subTest(path=path):
                with patch.object(routes, "not_built") as handler_body:
                    status, payload = invoke("OPTIONS", path, headers={"origin": "https://dashboard.example.test"})
                self.assertEqual(status, 204)
                self.assertIsNone(payload)
                handler_body.assert_not_called()

    def test_preflight_is_logged_as_preflight(self):
        with self.assertLogs("froop.api", level="INFO") as logs:
            invoke("OPTIONS", "/student@example.edu")
        record = json.loads(logs.records[-1].getMessage())
        self.assertEqual((record["route"], record["status"], record["sub"]), ("preflight", 204, None))
        self.assertNotIn("student@example.edu", "\n".join(logs.output))

    def test_blank_sub_claim_is_401(self):
        status, _ = invoke("GET", "/me", sub="   ")
        self.assertEqual(status, 401)

    def test_fixed_feed_has_no_private_board_or_refresh_routes(self):
        # WEB-015 and JDM-I01 amendment A.
        for method, path in [
            ("POST", "/sources"),
            ("DELETE", "/sources/gh.acme"),
            ("POST", "/sources/jobicy.engineering/refresh"),
        ]:
            with self.subTest(route=f"{method} {path}"):
                status, payload = invoke(method, path, sub=SUB, body={"board": "acme"})
                self.assertEqual(status, 404)
                self.assertEqual(payload["error"]["code"], "not_found")


class Criterion3SubComesOnlyFromClaims(unittest.TestCase):
    def test_handler_receives_the_claims_sub(self):
        for method, path, body in ROUTES:
            with self.subTest(route=f"{method} {path}"):
                with patch.object(routes, "not_built", return_value={}) as handler_body:
                    invoke(method, path, sub=SUB, body=body)
                self.assertEqual(handler_body.call_count, 1)
                self.assertEqual(handler_body.call_args.args[0], SUB)

    def test_sub_in_query_is_ignored(self):
        with patch.object(routes, "not_built", return_value={}) as handler_body:
            invoke("GET", "/matches", sub=SUB, query=f"sub={OTHER_SUB}&userId={OTHER_SUB}")
        self.assertEqual(handler_body.call_args.args[0], SUB)

    def test_sub_in_path_is_ignored(self):
        with patch.object(routes, "not_built", return_value={}) as handler_body:
            invoke("GET", f"/matches/{OTHER_SUB}", sub=SUB)
        self.assertEqual(handler_body.call_args.args[0], SUB)

    def test_sub_in_body_is_rejected_not_used(self):
        with patch.object(routes, "not_built", return_value={}) as handler_body:
            status, _ = invoke("POST", "/uploads", sub=SUB, body={"regenerate": False, "sub": OTHER_SUB})
        self.assertEqual(status, 400)
        handler_body.assert_not_called()

    def test_sub_in_a_header_is_ignored_without_claims(self):
        status, _ = invoke("GET", "/me", headers={"x-sub": OTHER_SUB, "x-user-id": OTHER_SUB})
        self.assertEqual(status, 401)


class Criterion4ErrorShape(unittest.TestCase):
    def test_401_shape(self):
        status, payload = invoke("GET", "/me")
        self.assertEqual(status, 401)
        assert_error_shape(self, payload)

    def test_404_shape_for_an_unknown_path(self):
        status, payload = invoke("GET", "/no-such-endpoint", sub=SUB)
        self.assertEqual(status, 404)
        assert_error_shape(self, payload)

    def test_wrong_method_is_404_not_405(self):
        status, payload = invoke("PATCH", "/me", sub=SUB)
        self.assertEqual(status, 404)
        assert_error_shape(self, payload)

    def test_400_shape(self):
        status, payload = invoke("PUT", "/me", sub=SUB, body={"deliveryMode": "daily"})
        self.assertEqual(status, 400)
        assert_error_shape(self, payload)

    def test_a_handler_error_keeps_its_status_and_shape(self):
        for status_code, code in [(404, "not_found"), (409, "conflict"), (429, "too_many_requests")]:
            with self.subTest(status=status_code):
                error = routes.ApiError(status_code, code, "Example.")
                with patch.object(routes, "not_built", side_effect=error):
                    status, payload = invoke("GET", "/matches/jobicy.1", sub=SUB)
                self.assertEqual(status, status_code)
                self.assertEqual(payload, {"error": {"code": code, "message": "Example."}})

    def test_unhandled_exception_is_500_with_no_detail(self):
        secret = "database password hunter2 at /var/task/froop_api/routes.py"
        with patch.object(routes, "not_built", side_effect=RuntimeError(secret)):
            with self.assertLogs("froop.api", level="INFO") as logs:
                status, payload = invoke("GET", "/me", sub=SUB)
        self.assertEqual(status, 500)
        self.assertEqual(payload, {"error": {"code": "internal_error", "message": "Something went wrong."}})
        text = json.dumps(payload) + "\n".join(logs.output)
        for leaked in ("hunter2", "Traceback", "routes.py", "/var/task"):
            self.assertNotIn(leaked, text)


class Criterion5UnknownFields(unittest.TestCase):
    def test_unknown_field_is_400(self):
        cases = [
            (
                "PUT",
                "/me",
                {
                    "deliveryMode": "daily",
                    "titleIncludes": [],
                    "titleExcludes": [],
                    "locationIncludes": [],
                    "isAdmin": True,
                },
            ),
            ("POST", "/uploads", {"regenerate": True, "fileName": "resume.tex"}),
        ]
        for method, path, body in cases:
            with self.subTest(route=f"{method} {path}"):
                with patch.object(routes, "not_built") as handler_body:
                    status, payload = invoke(method, path, sub=SUB, body=body)
                self.assertEqual(status, 400)
                self.assertEqual(payload["error"]["code"], "invalid_request")
                handler_body.assert_not_called()

    def test_malformed_json_is_400(self):
        status, payload = invoke("PUT", "/me", sub=SUB, raw_body="{not json")
        self.assertEqual(status, 400)
        assert_error_shape(self, payload)

    def test_error_message_does_not_repeat_the_input(self):
        status, payload = invoke("POST", "/uploads", sub=SUB, body={"Led a team of five engineers": 1})
        self.assertEqual(status, 400)
        self.assertNotIn("Led a team", json.dumps(payload))

    def test_upload_body_is_optional(self):
        status, _ = invoke("POST", "/uploads", sub=SUB)
        self.assertEqual(status, 501)


class Criterion6Logs(unittest.TestCase):
    TOKEN = "eyJhbGciOiJSUzI1NiJ9.secret-token-value.signature"
    EMAIL = "student@example.edu"
    RESUME = "Built a distributed cache that cut p99 latency by 40 percent"

    def test_each_request_logs_route_status_and_sub_as_json(self):
        with self.assertLogs("froop.api", level="INFO") as logs:
            invoke("GET", "/matches/jobicy.123", sub=SUB)
        record = json.loads(logs.records[-1].getMessage())
        self.assertEqual(record["route"], "/matches/{postingKey}")
        self.assertEqual(record["status"], 501)
        self.assertEqual(record["sub"], SUB)
        self.assertEqual(record["method"], "GET")

    def test_no_token_email_or_resume_text_in_logs(self):
        calls = [("GET", "/health", None)] + ROUTES + [("GET", "/no-such-endpoint", None)]
        for method, path, body in calls:
            for signed_in in (True, False):
                with self.subTest(route=f"{method} {path}", signed_in=signed_in):
                    # Put all three in the headers, the query, and the body, valid and invalid.
                    bodies = [dict(body or {}, note=self.RESUME, email=self.EMAIL, token=self.TOKEN)]
                    if body is not None:
                        bodies.append(body)
                    for sent in bodies:
                        with self.assertLogs("froop.api", level="INFO") as logs:
                            invoke(
                                method,
                                path,
                                sub=SUB if signed_in else None,
                                body=sent,
                                query=f"email={self.EMAIL}&q={self.RESUME.replace(' ', '+')}&token={self.TOKEN}",
                                headers={
                                    "authorization": f"Bearer {self.TOKEN}",
                                    "x-email": self.EMAIL,
                                    "x-note": self.RESUME,
                                },
                            )
                        output = "\n".join(logs.output)
                        for line in logs.records:
                            json.loads(line.getMessage())  # every line is JSON
                        self.assertNotIn(self.TOKEN, output)
                        self.assertNotIn("secret-token-value", output)
                        self.assertNotIn(self.EMAIL, output)
                        self.assertNotIn("distributed cache", output)
                        self.assertNotIn("distributed+cache", output)

    def test_unmatched_path_is_not_logged_verbatim(self):
        with self.assertLogs("froop.api", level="INFO") as logs:
            invoke("GET", f"/{self.EMAIL}", sub=SUB)
        record = json.loads(logs.records[-1].getMessage())
        self.assertEqual(record["route"], "unmatched")
        self.assertNotIn(self.EMAIL, "\n".join(logs.output))


class Criterion7DevClaims(unittest.TestCase):
    HEADERS = {"x-froop-dev-sub": SUB}

    def test_dev_header_is_ignored_when_the_setting_is_off(self):
        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop("FROOP_DEV_AUTH", None)
            status, _ = invoke("GET", "/me", headers=self.HEADERS)
        self.assertEqual(status, 401)

    def test_dev_header_works_when_the_setting_is_on(self):
        with patch.dict(os.environ, {"FROOP_DEV_AUTH": "1"}):
            os.environ.pop("AWS_LAMBDA_FUNCTION_NAME", None)
            with patch.object(routes, "not_built", return_value={}) as handler_body:
                status, _ = invoke("GET", "/me", headers=self.HEADERS)
        self.assertEqual(status, 200)
        self.assertEqual(handler_body.call_args.args[0], SUB)

    def test_setting_on_without_the_header_is_still_401(self):
        with patch.dict(os.environ, {"FROOP_DEV_AUTH": "1"}):
            os.environ.pop("AWS_LAMBDA_FUNCTION_NAME", None)
            status, _ = invoke("GET", "/me")
        self.assertEqual(status, 401)

    def test_setting_is_ignored_inside_lambda(self):
        env = {"FROOP_DEV_AUTH": "1", "AWS_LAMBDA_FUNCTION_NAME": "froop-dev-api"}
        with patch.dict(os.environ, env):
            status, _ = invoke("GET", "/me", headers=self.HEADERS)
        self.assertEqual(status, 401)

    def test_other_values_of_the_setting_do_not_enable_it(self):
        for value in ("0", "true", "yes", ""):
            with self.subTest(value=value):
                with patch.dict(os.environ, {"FROOP_DEV_AUTH": value}):
                    os.environ.pop("AWS_LAMBDA_FUNCTION_NAME", None)
                    status, _ = invoke("GET", "/me", headers=self.HEADERS)
                self.assertEqual(status, 401)

    def test_authorizer_claims_win_over_the_dev_header(self):
        with patch.dict(os.environ, {"FROOP_DEV_AUTH": "1"}):
            os.environ.pop("AWS_LAMBDA_FUNCTION_NAME", None)
            with patch.object(routes, "not_built", return_value={}) as handler_body:
                invoke("GET", "/me", sub=SUB, headers={"x-froop-dev-sub": OTHER_SUB})
        self.assertEqual(handler_body.call_args.args[0], SUB)


if __name__ == "__main__":
    unittest.main()
