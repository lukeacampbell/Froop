# Experience Bank Test Plan

Owner: Ryan Fusco. Phase 3 draft, 2026-12-07. Approved by: Ryan Fusco (2026-12-08), as owner of this area.
Covers `experience-bank/implementation-plan.md` (EB-T01 to EB-T12) and the interfaces EB-I01 to EB-I03. Layers and the meaning of `Pass` / `Not Run` are in `AGENTS.md` in this folder.

Unit tests live in `libs/experience_bank/` and `services/parser/`. They run with `python scripts/run_tests.py libs/experience_bank services/parser`.

## Task cases

### EB-TC-01: Experience-bank package stores, reads, replaces and deletes a bank
Covers: EB-T01 (criteria 1 to 7), EB-I03
Type: unit
Preconditions: moto table from `froop_keys.testing`
Steps: run `libs/experience_bank/test_bank.py`
Expected: every criterion's test passes; keys come only from the key builders.
Status: Pass

### EB-TC-02: Upload links (`create_upload`)
Covers: EB-T02 (criteria 1 to 4), EB-I01
Type: unit
Preconditions: moto S3
Steps: run `test_create_upload.py`
Expected: a link is issued under the student's `sub` only, with the size and type limits the criteria name.
Status: Pass

### EB-TC-03: Upload is read safely
Covers: EB-T03 (criteria 1 to 4)
Type: unit
Preconditions: moto S3
Steps: run `services/parser/test_reader.py`, `test_reader_comment_rule.py`, `test_reader_unclosed_link.py`
Expected: oversize, wrong-type and non-UTF-8 uploads are refused; the LaTeX is only read as text.
Status: Pass

### EB-TC-04: Parser builds header, sections, entries, bullets, skills without an LLM
Covers: EB-T04 (criteria 1 to 9)
Type: unit
Preconditions: sample resumes from EB-T08
Steps: run `test_structure.py`, `test_bank_items.py`, `test_bank_fixtures.py`
Expected: bullets are verbatim; the structure matches the fixtures.
Status: Pass

### EB-TC-05: Replacing the bank is safe
Covers: EB-T05 (criteria 1 to 6)
Type: unit
Preconditions: moto table and S3
Steps: run `test_replace_bank.py`, including a failure part-way through
Expected: the old bank stays whole until the new one is complete; a retry is safe.
Status: Pass

### EB-TC-06: Leftover sections classified with Bedrock under the budget
Covers: EB-T06 (criteria 1 to 9)
Type: unit
Preconditions: Bedrock faked with Stubber; budget package faked
Steps: run `services/parser/test_classify.py`
Expected: the model sees only leftover sections; refusals fall back without altering text; spend is reserved first.
Status: Pass

### EB-TC-07: Parser Lambda wiring
Covers: EB-T07 (criteria 1 to 6)
Type: unit
Preconditions: moto S3 and SQS; fake Bedrock
Steps: run `services/parser/test_handler.py`; a duplicate delivery of the same S3 event
Expected: the upload ends `parsed` or `failed`; the second delivery changes nothing. The live criteria are checked by `SYS-TC-02`.
Status: Not Run

### EB-TC-08: Synthetic sample resumes
Covers: EB-T08 (criteria 1 to 3)
Type: unit
Preconditions: none
Steps: run `libs/experience_bank/test_samples.py`
Expected: samples parse and carry no real personal data.
Status: Pass

### EB-TC-09: `%` in link addresses and unclosed links
Covers: EB-T09 (criteria 1 to 4), EB-T10 (criteria 1 to 5), EB-T11 (criteria 1 to 4), EB-T12 (criteria 1 to 5)
Type: unit
Preconditions: none
Steps: run `test_link_percent.py`, `test_comment_ranges.py`, `test_latex_text.py`, `test_unclosed_link_comments.py` in the library and the parser folders
Expected: link `%` stays in `text`; real comments are dropped; the library and the parser agree.
Status: Pass

## Interface cases

### EB-TC-10: EB-I01 upload object contract is the same on both sides
Covers: EB-I01
Type: integration
Preconditions: the API's `contracts/` fixture and the parser's event fixture
Steps: validate the API's upload message and the S3 key layout against the parser's reader
Expected: both accept the same key and metadata. Audit whether a fixture already exists (new if not).
Status: Not Run

### EB-TC-11: EB-I02 term resolver
Covers: EB-I02
Type: unit
Preconditions: none
Steps: audit which test pins the resolver's contract; add one if missing
Expected: the resolver's inputs and outputs match the interface.
Status: Not Run

## New cases (gaps)

### EB-TC-12: Real-sized resumes parse inside every limit
Covers: EB-T03 (criterion 1), EB-T04 (criteria 1 to 9), EB-T06
Type: unit
Preconditions: sample resumes at one, two and three pages, long bullets, many sections (synthetic, no real people); limits read from the parser's configuration, not copied into the test
Steps: parse each; count Bedrock calls and bytes sent
Expected: parses or fails with the documented reason; never truncates a student's words. Part of OPS-T16.
Status: Not Run

### EB-TC-13: Hostile `.tex` is read, never run
Covers: EB-T03 (criteria 1 to 4), EB-009
Type: unit
Preconditions: a synthetic file with `\write18`, `\input{/etc/passwd}`, `\immediate\write`, a very long line, and invalid UTF-8
Steps: feed it to the reader and the structure scan
Expected: no file is opened, no process runs, text is preserved or the upload is refused. Also see `SYS-TC-15`.
Status: Not Run

### EB-TC-14: Parser logs carry no resume text
Covers: EB-T07
Type: unit
Preconditions: capture logs with a canary phrase in the resume
Steps: parse the canary resume, including a failure path (`services/parser/test_log_privacy.py`, OPS-T17)
Expected: the canary never appears in any log line. Part of OPS-T17.
Status: Pass
