# API (web-app-and-api)

The Froop API Lambda: FastAPI behind API Gateway, adapted to Lambda with Mangum.
Owner: Graham Cohick. Contract: WEB-I01 in
`planning/architecture/web-app-and-api/architecture.md`.

## What's built

WEB-T01, request handling only:

- `GET /health`, the one route without sign-in.
- Every signed-in route in WEB-001, except the three WEB-015 removes. Each
  answers 501 `not_implemented` until its own task (WEB-T05 to WEB-T10) builds it.
- The user is the `sub` claim from API Gateway's JWT authorizer (WEB-005). It is
  checked before the body is read, and never taken from the path, query, or body.
- One error shape, `{"error": {"code", "message"}}`, and 400 for unknown fields.
- One JSON log line per request: method, route template, status, and `sub`.

Nothing here talks to AWS yet. There is no Dockerfile or Terraform: the image and
the API Gateway setup are WEB-T03.

## Run the tests

From the repository root, with Python 3.12 or later:

```sh
python -m venv services/api/.venv
services/api/.venv/bin/pip install -r services/api/requirements-dev.txt
cd services/api && .venv/bin/python -m unittest discover -s . -t .
```

## Local sign-in for development

Deployed, the only source of identity is the authorizer's claims. On your own
machine you can set `FROOP_DEV_AUTH=1` and send an `x-froop-dev-sub` header to
act as a test user. The setting is ignored inside Lambda.
