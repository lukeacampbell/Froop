"""Shared test helpers for the API (WEB-T01)."""
import json

from handler import handler

SUB = "11111111-2222-3333-4444-555555555555"
OTHER_SUB = "99999999-8888-7777-6666-000000000000"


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
