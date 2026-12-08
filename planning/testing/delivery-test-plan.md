# Delivery Test Plan

Owner: Ryan Fusco. Phase 3 draft, 2026-12-07. Approved by: Ryan Fusco (2026-12-08), as owner of this area.
Covers `delivery/implementation-plan.md` (DEL-T01 to DEL-T08) and DEL-I01. Layers and statuses are explained in `AGENTS.md` in this folder.

Unit tests live in `services/renderer/` and `services/notifier/`. The TeX tests need `pdflatex`, so CI runs them inside the renderer image (`Renderer TeX tests (in the renderer image)`). Locally without TeX they skip or fail; don't count a local run.

## Task cases

### DEL-TC-01: The Froop resume template
Covers: DEL-T01 (criteria 1 to 5)
Type: unit
Preconditions: renderer image
Steps: run `test_template.py` in the image
Expected: the template compiles to a one-page PDF with the allowed macros only.
Status: Pass

### DEL-TC-02: Sanitize source and compile safely
Covers: DEL-T02 (criteria 1 to 4)
Type: unit
Preconditions: renderer image
Steps: run `test_sanitize.py`, `test_compile.py`
Expected: disallowed macros and file access are stripped or refused; compile has no shell escape and a time limit.
Status: Pass

### DEL-TC-03: Fit to one page without changing words
Covers: DEL-T03 (criteria 1 to 7)
Type: unit
Preconditions: renderer image
Steps: run `test_fit.py` with short and very long banks
Expected: one page, bullets verbatim, or a documented refusal when it cannot fit.
Status: Pass

### DEL-TC-04: Bullets with no role or project
Covers: DEL-T08 (criteria 1 to 5)
Type: unit
Preconditions: renderer image
Steps: run the DEL-T08 tests in the renderer folder
Expected: such bullets render under their section.
Status: Pass

### DEL-TC-05: The Renderer Lambda
Covers: DEL-T04 (criteria 1 to 7), DEL-I01
Type: unit
Preconditions: moto S3, SQS
Steps: run `test_handler.py`, `test_del_i01_contract.py`; duplicate delivery of one render message
Expected: one PDF at the `resume/` key, written once; a bad message goes to the DLQ path.
Status: Pass

### DEL-TC-06: Instant emails are sent at most once
Covers: DEL-T05 (criteria 1 to 6)
Type: unit
Preconditions: moto DynamoDB; SES faked
Steps: run `services/notifier/test_instant.py`; call the handler twice for one match
Expected: one send; the second call is a no-op.
Status: Pass

### DEL-TC-07: Digest schedules and digest emails
Covers: DEL-T06 (criteria 1 to 7)
Type: unit
Preconditions: moto DynamoDB; SES faked
Steps: run `services/notifier/test_digest.py`
Expected: one digest per student per period; links are signed and expire; matches already sent are not repeated.
Status: Pass

### DEL-TC-08: Terraform for the Renderer, Notifier and schedules
Covers: DEL-T07 (criteria 1 to 5)
Type: integration
Preconditions: mocked provider
Steps: `terraform test` in `infra/modules/resumes`; live checks in `SYS-TC-06`, `SYS-TC-07`
Expected: configuration checks pass. The live criteria are Not Run.
Status: Not Run

## Interface cases

### DEL-TC-09: DEL-I01 resume PDF objects are the contract the API reads
Covers: DEL-I01
Type: integration
Preconditions: the Renderer's `contracts/` fixture
Steps: the API's link builder reads the fixture's key; a link to a missing key fails safely
Expected: key layout agrees on both sides. Cross-area part is `SYS-TC-18`.
Status: Not Run

## New cases (gaps)

### DEL-TC-10: Render a PDF from realistic banks and open it live
Covers: DEL-T03, DEL-T04
Type: e2e
Preconditions: dev deployed; a render message from the Matcher
Steps: part of `SYS-TC-06`
Expected: one page, text matches the bank, the object exists under the student's `sub`.
Status: Not Run

### DEL-TC-11: Notifier logs carry no email addresses or resume text
Covers: DEL-T05, DEL-T06
Type: unit
Preconditions: captured logs; a canary address and canary bullet
Steps: send instant and digest paths, with a failure (`services/notifier/test_log_privacy.py` and `test_log_privacy_digest.py`; the Renderer's is `services/renderer/test_log_privacy.py`, OPS-T17)
Expected: neither canary appears in logs. Part of OPS-T17.
Status: Pass

### DEL-TC-12: SES sandbox refusal is handled
Covers: DEL-T05 (criteria 1 to 6)
Type: unit
Preconditions: SES faked to return the not-verified error
Steps: send to an unverified recipient
Expected: no crash loop; the match is not marked sent; the error is logged without the address.
Status: Not Run
