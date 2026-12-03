# API (web-app-and-api)

The Froop API Lambda: FastAPI behind API Gateway, adapted to Lambda with Mangum.
Owner: Graham Cohick. Contract: WEB-I01 in
`planning/architecture/web-app-and-api/architecture.md`.

## What's built

- **Request handling (WEB-T01).** `GET /health` is the one route without sign-in.
  The user is the `sub` claim from API Gateway's JWT authorizer (WEB-005), checked
  before the body is read. One error shape, `{"error": {"code", "message"}}`, 400
  for unknown fields, and one JSON log line per request.
- **Profile and settings (WEB-T05).** `GET /me` creates a student's Profile and
  Settings the first time, and `PUT /me` replaces the settings after checking them.
- Every other signed-in route in WEB-001 answers 501 `not_implemented` until its
  own task (WEB-T06 to WEB-T10) builds it.

Handlers are thin: each calls a store that takes its AWS clients as arguments
(`froop_api/profile.py`), and `froop_api/deps.py` builds the store from
environment variables on first use: `TABLE_NAME` and `USER_POOL_ID`.

## Run the tests

From the repository root, with Python 3.12:

```sh
python -m pip install -r requirements-dev.txt -r services/api/requirements.txt
python scripts/run_tests.py services/api
```

The tests use no real AWS: DynamoDB is `moto`'s, built from the shared table
definition (`froop_keys.testing`), and Cognito is a small fake.

## Local sign-in for development

Deployed, the only source of identity is the authorizer's claims. On your own
machine you can set `FROOP_DEV_AUTH=1` and send an `x-froop-dev-sub` header to
act as a test user. The setting is ignored inside Lambda.
