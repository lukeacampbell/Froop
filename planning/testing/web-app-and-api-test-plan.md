# Web App and API Test Plan

Owner: Graham Cohick. Phase 3 draft, 2026-12-07, written by Ryan Fusco's agent. Every case is `Proposed` for Graham; approval is not recorded. Approved by: _none yet_ (Graham Cohick to review).
Covers `web-app-and-api/implementation-plan.md` (WEB-T01 to WEB-T17) and WEB-I01, WEB-I02. Layers and statuses are in `AGENTS.md` in this folder.

API unit tests are in `services/api/tests/`; dashboard tests are in `web/src/` (Vitest, run by the CI `web` job).

## Task cases

### WEB-TC-01: Request handling, student identity and errors
Covers: WEB-T01 (criteria 1 to 7), WEB-I02
Type: unit
Preconditions: none
Steps: run `test_request_handling.py`; a request with a `sub` in the body or query
Expected: identity comes only from the token; a forged `sub` is ignored; errors have the documented shape.
Status: Pass

### WEB-TC-02: Profile and settings
Covers: WEB-T05 (criteria 1 to 6), DB-I05
Type: unit
Preconditions: moto
Steps: run `test_profile_settings.py`
Expected: `GET /me` and `PUT /me` follow the criteria, including defaults.
Status: Pass

### WEB-TC-03: Upload link and experience bank endpoints
Covers: WEB-T06 (criteria 1 to 5)
Type: unit
Preconditions: moto
Steps: run `test_upload_and_bank.py`
Expected: links scoped to the caller; `DELETE /experience` removes the bank. Live deletion: `SYS-TC-10`.
Status: Pass

### WEB-TC-04: Sources and subscriptions
Covers: WEB-T07 (criteria 1 to 7)
Type: unit
Preconditions: moto
Steps: run `test_sources_subscriptions.py`
Expected: criteria pass.
Status: Pass

### WEB-TC-05: Matches feed and one match
Covers: WEB-T08 (criteria 1 to 8), WEB-T17 (criteria 1 to 3)
Type: unit
Preconditions: moto; CloudFront signing faked
Steps: run `test_matches.py`
Expected: only the caller's matches; the signed link is short-lived; attribution is returned.
Status: Pass

### WEB-TC-06: Mark applied
Covers: WEB-T09 (criteria 1 to 5)
Type: unit
Preconditions: moto
Steps: run `test_applied.py`
Expected: criteria pass.
Status: Pass

### WEB-TC-07: Regeneration requests
Covers: WEB-T10 (criteria 1 to 8), JDM-I05
Type: unit
Preconditions: moto
Steps: run `test_regeneration.py`
Expected: a request is stored per DB-I04 amendment A. Nothing consumes it yet (`SYS-TC-09`).
Status: Pass

### WEB-TC-08: Provision sign-in, API and CloudFront
Covers: WEB-T02 (criteria 1 to 5), WEB-T03 (criteria 1 to 6), WEB-T04 (criteria 1 to 5)
Type: integration
Preconditions: mocked provider
Steps: `terraform test` in `infra/modules/app` (`sign_in`, `api`, `cloudfront` tests); live sign-in `SYS-TC-01`
Expected: configuration checks pass. WEB-T04 is In Progress; its live criteria are `SYS-TC-06`.
Status: Not Run

### WEB-TC-09: Dashboard shell and sign-in
Covers: WEB-T11 (criteria 1 to 9)
Type: unit
Preconditions: none
Steps: run `auth.test.ts`, `config.test.ts`, `routes.test.ts`, `App.test.tsx`
Expected: tests pass; the real sign-in was checked on dev 2026-12-07.
Status: Pass

### WEB-TC-10: Dashboard screens
Covers: WEB-T12 (criteria 1 to 6), WEB-T13 (criteria 1 to 5), WEB-T14 (criteria 1 to 8), WEB-T15 (criteria 1 to 5)
Type: unit
Preconditions: none
Steps: run `screens/Resume`, `Sources`, `Matches`, `Match`, `Settings` tests, `api.test.ts`
Expected: tests pass.
Status: Pass

### WEB-TC-11: Build and publish the dashboard in CI
Covers: WEB-T16 (criteria 1 to 6)
Type: integration
Preconditions: `deploy.yml`
Steps: the `web` CI job (type check, tests, build) and the served-commit check in `deploy.yml`; `servedVersion.test.ts`
Expected: the served dashboard reports the deployed commit. In Progress.
Status: Not Run

## Interface cases

### WEB-TC-12: WEB-I01 public REST API
Covers: WEB-I01
Type: integration
Preconditions: the API's `contracts/` fixtures
Steps: validate every route's sample request and response; the dashboard's `api.ts` types use the same shapes
Expected: server and client agree; unknown fields are refused or ignored as the interface says.
Status: Not Run

## New cases (gaps)

### WEB-TC-13: One student cannot read or delete another's data
Covers: WEB-T05 to WEB-T10, WEB-I02
Type: unit
Preconditions: two users with a bank, a match and a PDF each
Steps: user B asks for user A's match key, bank, and signed link
Expected: not found or forbidden for every route. Live repeat in `SYS-TC-16`.
Status: Not Run

### WEB-TC-14: API logs carry no tokens, emails or resume text
Covers: WEB-T01, WEB-005
Type: unit
Preconditions: canary token and email in the request
Steps: call routes, including errors
Expected: no canary in any log line. Part of OPS-T17.
Status: Not Run

### WEB-TC-15: Browser smoke against dev
Covers: WEB-T11 to WEB-T15
Type: e2e
Preconditions: dev deployed; a test user (OPS-T14)
Steps: sign in, open Resume, Sources, Matches, Settings in a headless browser
Expected: no console errors; each screen renders. After the demo (OPS-T19).
Status: Not Run
