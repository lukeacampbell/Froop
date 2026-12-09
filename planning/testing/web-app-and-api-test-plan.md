# Web App and API Test Plan

Owner: Graham Cohick. Phase 3 plan, drafted 2026-12-07 by Ryan Fusco's agent and corrected against the real tests on 2026-12-08 (commit ea5bc1f). Approved by: Graham Cohick (2026-12-08), as owner of this area. The approval covers this file only; the shared plans (database, build-and-operation, system) are approved separately, by all three owners as of 2026-12-08.
Covers `web-app-and-api/implementation-plan.md` (WEB-T01 to WEB-T17) and WEB-I01, WEB-I02. Layers and statuses are in `AGENTS.md` in this folder.

API unit tests are in `services/api/tests/`; dashboard tests are in `web/src/` (Vitest, run by the CI `web` job).

## Task cases

### WEB-TC-01: Request handling, student identity and errors
Covers: WEB-T01 (criteria 1 to 7), WEB-I02
Type: unit
Preconditions: none
Steps: run `test_request_handling.py`, which includes requests that carry another student's `sub` in the body or query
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
Expected: configuration checks pass. WEB-T04 is Done (2026-12-07, after the live signed-link check); its live criteria are `SYS-TC-06`.
Status: Not Run

### WEB-TC-09: Dashboard shell and sign-in
Covers: WEB-T11 (criteria 1 to 9)
Type: unit
Preconditions: none
Steps: run `auth.test.ts`, `config.test.ts`, `routes.test.ts`, `App.test.tsx`, and `project.test.ts` (criteria 7 to 9, checked against the project's own files)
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
Expected: the served dashboard reports the deployed commit. Passed 2026-12-09: Deploy runs on `main` pass "Build and publish the dashboard" with the served-commit check (for example 48202868869), and the `web` CI job is a required check (#142).
Status: Pass

## Interface cases

### WEB-TC-12: WEB-I01 public REST API
Covers: WEB-I01
Type: integration
Preconditions: none. `services/api` has no `contracts/` fixtures; the API's own OpenAPI schema is the contract.
Steps: the `api-types.yml` workflow ("Dashboard types match the API schema", WEB-T16 criterion 6) regenerates `web/src/api-types.gen.ts` from the API's schema and fails if it differs from the committed file. Sample request and response fixtures per route would be new work.
Expected: server and client agree; unknown fields are refused or ignored as the interface says.
Status: Not Run

## Cross-cutting cases

WEB-TC-13 and WEB-TC-14 were drafted as gaps. Graham Cohick's check on 2026-12-08 found that the tests already exist, so both now name them. WEB-TC-15 is still new.

### WEB-TC-13: One student cannot read or delete another's data
Covers: WEB-T05 to WEB-T10, WEB-I02
Type: unit
Preconditions: moto; two students
Steps: run the other-student tests that already exist in `services/api/tests/`:
- `test_matches.py`: `test_another_students_match_is_404`, `test_the_feed_never_includes_another_students_matches`, the two other-student cursor tests, and `Criterion6SignedPaths` (a signed path always starts with the caller's folder)
- `test_applied.py`: `test_another_students_match_is_404_and_untouched`
- `test_regeneration.py`: `test_a_match_that_does_not_exist_or_is_another_students_is_404`
- `test_upload_and_bank.py`: `test_one_student_never_sees_anothers_bank`, `test_it_leaves_other_students_alone` (delete)
- `test_profile_settings.py`: `test_one_students_put_does_not_change_anothers_settings`, `test_another_students_id_in_the_request_is_never_used`
- `test_sources_subscriptions.py`: the two other-student subscription tests
Expected: not found for every route, and nothing of the other student's is changed. A signed link is returned only by `GET /matches/{postingKey}`, which is 404 for another student's match. Live repeat in `SYS-TC-16`.
Status: Pass

### WEB-TC-14: API logs carry no tokens, emails or resume text
Covers: WEB-T01, WEB-005
Type: unit
Preconditions: canary token, email and resume text in the request
Steps: run `test_request_handling.py::test_no_token_email_or_resume_text_in_logs`, which already exists. It sends all three in the headers, query and body of every route, signed in and not, including an unknown path. `test_unmatched_path_is_not_logged_verbatim` and `test_matches.py::test_the_key_never_reaches_the_response_or_the_log` cover the path and the signing key.
Expected: no canary in any log line, and every line is JSON. The scan of the other services' logs is OPS-T17.
Status: Pass

### WEB-TC-15: Browser smoke against dev
Covers: WEB-T11 to WEB-T15
Type: e2e
Preconditions: dev deployed; a test user (OPS-T14)
Steps: sign in, open Resume, Sources, Matches, Settings in a headless browser
Expected: no console errors; each screen renders. After the demo (OPS-T19). Passed 2026-12-09 on dev through OPS-T19.
Status: Pass
