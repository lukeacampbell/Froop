# Froop AWS deploy tracker

**Purpose.** The single living checklist of everything needed to get Froop working on AWS dev (`us-east-1`, one environment, OPS-013) by the project deadline, **2026-12-09**. It is the status companion to the OPS-T10 manual-steps runbook: the runbook says *how*, this file says *where we are*.
**Last updated:** 2026-12-07 (Ryan Fusco, for Graham Cohick, re-checked AWS-09 and AWS-31 against AWS read-only); 2026-12-06 (Luke Campbell verified AWS-14 and updated AWS-44 and AWS-50; other rows retain evidence from `main` at commit fd9e2e7, PRs and workflow runs via `gh`, and the task statuses in the area plans). Nothing here was re-checked against AWS itself unless a row says so.

## How to update (rules)

- Whoever performs, verifies, or unblocks an AWS step updates its row **in the same change**: status, evidence, and the date.
- Agents read this file before any AWS or deploy work. The `aws-deploy-tracker` subagent (`.claude/agents/aws-deploy-tracker.md`, OPS-T10) reconciles it on request.
- The tracker never contains secrets: no keys, tokens, email addresses, or the ARNs of secrets. Evidence is a PR number, a commit, a date, or a one-line summary of a command's result.
- Planning-only edits to this file may go straight to `main`. Mark anything you could not check as `Not started (unverified)`.
- Status values: Not started, In progress, Done, Blocked.

## 1. Account and one-time manual steps

| ID | Step | Owner | Depends on | Status | Evidence | Source |
|---|---|---|---|---|---|---|
| AWS-01 | Account hygiene: root MFA, no root keys, billing alerts, Cost Explorer, S3 account-level Block Public Access | Ryan | none | In progress | Account-level S3 Block Public Access on, verified 2026-12-06. Admin MFA skipped by Ryan's decision (2026-12-06) for the course timeline; revisit if the account outlives the course | OPS-T11 c1 |
| AWS-02 | Teammate IAM users and group `froop-developers` | Ryan | none | Done | Created 2026-12-02 (users, group, two policies, password policy) | OPS-T11 c3 |
| AWS-03 | Lambda concurrency quota (at least 50) | Ryan | none | Done | Limit is 1,000, checked read-only 2026-12-03 | OPS-T11 c7 |
| AWS-04 | Credits and free-tier check, written in the runbook | Ryan | none | Done | Checked 2026-12-07 (Cost Explorer, Free Tier API): AWS free plan, about $199.84 of credits left, plan expires 2027-03-02. Credits have offset all spend so far (ECR, S3, DynamoDB, API Gateway, Secrets Manager; about $0.11). Bedrock not used yet, so whether credits cover it shows after the first parse | OPS-T11 c2 |
| AWS-05 | Bedrock model access for the parser model (Amazon Nova Micro, `us.amazon.nova-micro-v1:0`) | Ryan | none | Done | AVAILABLE and AUTHORIZED, no form needed (checked 2026-12-03) | OPS-T11 c8, EB-024 |
| AWS-06 | Decide and enable the Matcher model; record its price | Ryan, Luke | none | Done | Ryan Fusco chose Amazon Nova Micro (`us.amazon.nova-micro-v1:0`) for the Matcher, same as the parser (2026-12-06); Luke to confirm for ranking quality | OPS-T11 c8, JDM-T05 |
| AWS-07 | `bedrock_pricing` value for the reservation package (version, per-token prices) | Luke, Ryan | AWS-05, AWS-06 | Done | Price verified with the AWS Price List API 2026-12-06 (35 / 140 micro-USD per 1000 tokens); set in TF_VARS_JSON as version `aws-price-list-2026-12-06` | JDM-I04 |
| AWS-08 | SES: verify the sender address (`ses_sender_address`) and the team and demo recipient addresses (sandbox) | Ryan | none | Done | 2026-12-07: sender and the three team recipient identities all SUCCESS (sesv2 list-email-identities). Account still in the sandbox: only these four can receive mail; free-mail sender, so check spam | OPS-008, OPS-T10 |
| AWS-09 | CloudFront key pair: create by hand, commit the public half as `signing_public_key.pem` | Ryan | none | Done | Key pair generated outside the repository 2026-12-06; public half on `main` (PR #77, `infra/envs/dev/signing_public_key.pem`); 2026-12-07: the key registered in CloudFront's key group matches it (read-only check) | OPS-014 |
| AWS-10 | Store the private key in the Secrets Manager secret Terraform creates, then delete the local copy | Ryan | AWS-09, AWS-29 | Done | Private key stored in the secret on 2026-12-07 (checked against the committed public key, never printed); the local copy is deleted (Ryan, 2026-12-07) | OPS-014, OPS-I03 |
| AWS-11 | Alarm email addresses (`alarm_email_addresses`) confirmed in SNS | Ryan | AWS-30 | Done | Three team addresses in `TF_VARS_JSON`, applied by the deploy on 2026-12-07; every recipient confirmed the SNS subscription (Ryan, 2026-12-07) | OPS-T08 |
| AWS-12 | Runbook written in `infra/` (OPS-T10) and followed from a fresh clone | Ryan | AWS-01 to AWS-11 | Not started | OPS-T10 is `Planned`; `infra/bootstrap/README.md` covers bootstrap only | OPS-T10 |

## 2. GitHub settings

| ID | Step | Owner | Depends on | Status | Evidence | Source |
|---|---|---|---|---|---|---|
| AWS-13 | Environment `froop-dev`: deployment branches `main` only, account-owner reviewer | Luke (repo owner) | AWS-26 | Done | Environment `froop-dev` exists with a main-only branch policy; no required reviewer (verified 2026-12-07) | OPS-T11 c5, bootstrap README |
| AWS-14 | Repository variables: `AWS_ACCOUNT_ID`, `AWS_REGION` (`us-east-1`), `AWS_DEPLOY_ROLE_ARN`, `AWS_PLAN_ROLE_ARN`, `TF_STATE_BUCKET`, `FROOP_PERMISSIONS_BOUNDARY_ARN`, `FROOP_TABLE_NAME`, `SCRAPER_ECR_REPOSITORY_URL` (they must be repository variables, not environment-only, because the plan job runs in no environment) | Luke, from Ryan's `terraform output` | AWS-26 | Done | All repository variables set, including `AWS_PLAN_ROLE_ARN` (2026-12-07) | OPS-T11 c5, OPS-T06 |
| AWS-15 | Optional repository variable `TF_VARS_JSON` (one JSON line: `render_queue`, `ses_sender_address`, `bedrock_pricing`, parser settings) | Ryan | AWS-06 to AWS-08, AWS-20 | In progress | TF_VARS_JSON set 2026-12-06 with `bedrock_model_matcher`, `bedrock_pricing`, `bedrock_pricing_version`, `ses_sender_address`. Still to add: `render_queue` (AWS-20) | OPS-T06 |
| AWS-16 | Make `ci.yml` a required check on `main`; branch protection (no force push or deletion); squash-only merges | Luke | PR #61 merged | Not started (unverified) | OPS-T06 criterion 4 and OPS-T13 criteria 3 and 5 are repository settings | OPS-T06 c4, OPS-T13 |
| AWS-17 | OIDC roles `froop-github-deploy` (main, `froop-dev`) and `froop-github-plan` (PRs) trust `lukeacampbell/Froop` | Ryan | none | Done | Both roles also trust the immutable subject `lukeacampbell@174220044/Froop@1445053829` (PR #78, bootstrap applied 2026-12-07) | OPS-T02, OPS-T11 c5 |

## 3. Code that must merge before the first apply

| ID | Step | Owner | Depends on | Status | Evidence | Source |
|---|---|---|---|---|---|---|
| AWS-18 | Data, ops skeleton, app, ingestion, resumes modules composed in `infra/envs/dev` | Ryan | none | Done | PR #59 (resumes) and earlier OPS-T03/T04 PRs merged on `main`; Terraform tests run with mocked providers only | OPS-T03, OPS-T04 |
| AWS-19 | Shared base image and SHA-tagged image builds | Ryan | none | Done | PR #57 merged | OPS-T05 |
| AWS-20 | Render queue wiring (`render_queue` variable, interim) until the ingestion module outputs it | Luke (JDM-T10), Ryan | OPS-Q14 | Blocked | JDM-T10 is `Blocked` on the OPS-I05 scheduling amendment; the `resumes` module isn't planned without it | OPS-Q14, JDM-T10 |
| AWS-21 | `ci.yml` remainder (lint, Terraform checks, plan with the read-only role, image builds, TeX tests) and `deploy.yml` | Ryan | AWS-19 | Done | PR #61 merged 2026-12-07; fixes #78, #80, #89 (images built without provenance/SBOM for Lambda) | OPS-T06 |
| AWS-22 | Parser Lambda wiring (EB-T07) | Ryan | none | In progress | PR #32 merged; `tests/parser.tftest.hcl` not run by CI until PR #61 | EB-T07 |
| AWS-23 | Renderer, Notifier, digest schedules (DEL-T07) | Ryan | none | In progress | PR #40 merged, 7 mocked Terraform checks | DEL-T07 |
| AWS-24 | App module: Cognito, API Gateway, API Lambda, CloudFront (WEB-T02 to T04) | Graham | none | Done | PRs #9, #30, #31 merged; applied to dev by Deploy run 47729581038 (2026-12-07) | WEB-T02, T03, T04 |
| AWS-25 | Ingestion module and the recovery worker (JDM-T10) with the OPS-I05 recovery amendment | Luke | OPS-I05 amendment accepted by Ryan and Graham, DB-I04 checkpoint item and key builder | Blocked | OPS-I05 amendment Accepted 2026-12-06 (Ryan, Graham; PR #72 merged). DB-I04 amendment D accepted 2026-12-07; its DB-T02 builder is in PR #82 | OPS-I05, JDM-T10 |
| AWS-25a | OPS-T08 (logging helper, dashboard, alarms) and OPS-T09 (budget alert) | Shared | none | Not started | Both `Planned` | OPS-T08, OPS-T09 |

## 4. Terraform applies, in order

Applies go through CI only, except bootstrap (OPS-T11 criterion 4). `discovery.yml` is the interim manual deploy for the Jobicy path (JDM-Q10) and shares the same state and lock.

| ID | Step | Owner | Depends on | Status | Evidence | Source |
|---|---|---|---|---|---|---|
| AWS-26 | `infra/bootstrap`: state bucket, CI roles, boundary, 7 ECR repositories | Ryan | AWS-01 | Done | Applied 2026-12-03, state moved into the bucket, second plan shows no changes, lock check passed | OPS-T02 |
| AWS-27 | Build and push images to ECR (api, scraper, parser, renderer, notifier) | CI | AWS-14, AWS-21 | Done | Deploy run 47729581038 (2026-12-07) pushed api, scraper, parser, renderer and notifier; matcher and dispatcher have no Dockerfile yet (JDM-T10) | OPS-T05, OPS-T06 |
| AWS-28 | Plan `infra/envs/dev` with the read-only role and read the result | Ryan | AWS-14, AWS-21 | Done | The read-only plan for dev passed in PR #80's CI (2026-12-07) | OPS-T06 |
| AWS-29 | Apply `data` (table, buckets, signing-key secret) and `ops` (topic, budget) | CI via `deploy.yml`, approved by the account owner | AWS-13, AWS-14, AWS-28 | Done | Deploy run 47729581038 (2026-12-07): table, uploads/resumes/static-site buckets, signing-key secret and the alarm topic exist. Checked read-only 2026-12-07: the table matches `table.json` (GSI1 to GSI3, TTL, on-demand, deletion protection on); all three buckets block public access; the resumes and static-site buckets are read only through CloudFront OAC; the secret policy admits only the api and notifier roles (OPS-T04, OPS-T07) | OPS-T04, OPS-T07 |
| AWS-30 | Apply `ops` alarms and budget (needs `alarm_email_addresses`) | CI | AWS-29, OPS-T08, OPS-T09 | Not started | Tasks `Planned` | OPS-T08, OPS-T09 |
| AWS-31 | Apply `app` (needs the API image and `signing_public_key.pem`) | CI | AWS-09, AWS-27, AWS-29 | Done | Deploy run 47729581038 (2026-12-07): user pool, API Lambda and CloudFront created; the dashboard URL returns 200. 2026-12-07 read-only checks against WEB-T02 to T04's criteria: WEB-T02 and WEB-T03 Done; WEB-T04 waits only on a signed URL returning a PDF (AWS-41), since unsigned and wrongly signed `resume/*` requests already get 403 | WEB-T02 to T04 |
| AWS-32 | Apply `ingestion` (needs the scraper image; `schedule_enabled` stays false until the smoke test) | CI or `discovery.yml` | AWS-27, AWS-29 | Done | Applied by Deploy run 47729581038 (2026-12-07): scraper Lambda, discovery queue and DLQ; the hourly schedule exists and is disabled | JDM-T10, JDM-Q10 |
| AWS-33 | Apply `resumes` (parser, Renderer, Notifier; needs `render_queue`, `ses_sender_address`, images) | CI | AWS-20, AWS-27, AWS-31 | Blocked | Needs AWS-20 | EB-T07, DEL-T07 |
| AWS-34 | Run the catalog seed script | Ryan | AWS-29 | Done | 2026-12-07: one discovery pass sent to the discovery queue; the catalog `META` item and the checkpoint exist, `lastSuccessAt` set, no error, 264 postings stored as the quiet baseline | OPS-T10, JDM-T03 |
| AWS-35 | Dashboard build with dev outputs, sync to the static-site bucket, CloudFront invalidation | CI via `deploy.yml` | AWS-31 | Done | Deploy run 47729581038 (2026-12-07): dashboard built, synced and invalidated | WEB-T16 |
| AWS-36 | Turn on schedules (`schedule_enabled`, `digest_schedules_enabled`) | Ryan | AWS-33, AWS-37 | Not started | Both default to false | OPS-T10 |

## 5. End-to-end smoke test

Do these in order on dev after AWS-36's prerequisites; record the date and a one-line result for each (no resume text, emails, or tokens).

| ID | Step | Owner | Depends on | Status | Evidence | Source |
|---|---|---|---|---|---|---|
| AWS-37 | Sign in through Cognito hosted UI; `GET /me`-style call succeeds | Graham | AWS-31, AWS-35 | Done | 2026-12-07: a temporary user signed in through the hosted UI code flow (PKCE); `GET /me` with the access token returned 200; the user and its items were deleted. ID tokens and SRP tokens get 403 by design (`openid` scope, WEB-002) | WEB-I02 |
| AWS-38 | Upload a `.tex` resume; the parser marks it `parsed`; the bank shows in the dashboard | Ryan, Graham | AWS-33, AWS-37 | Not started | | EB-T07, WEB-T06 |
| AWS-39 | Subscribe to the Jobicy feed; discovery runs once; postings appear | Luke | AWS-32, AWS-38 | In progress | 2026-12-07: discovery ran once on dev and stored postings (see AWS-34); subscribing a student is still to do | JDM-T10 |
| AWS-40 | Matcher creates a match and a render message; spend is reserved within caps | Luke | AWS-06, AWS-07, AWS-39 | Not started | | JDM-T05, JDM-T06 |
| AWS-41 | Renderer produces a one-page PDF; the dashboard link opens it | Ryan | AWS-33, AWS-40 | Not started | | DEL-T04, WEB-T04 c2 |
| AWS-42 | Email: instant mode sends one email; daily digest sends one with a signed link | Ryan | AWS-08, AWS-41 | Not started | | DEL-T05, DEL-T06 |
| AWS-43 | Delete the bank; confirm data is gone; redrive a DLQ once | Ryan | AWS-38 | Not started | | WEB-012, OPS-T10 |

## 6. Known blockers and risks

| ID | Risk | Owner | Depends on | Status | Evidence | Source |
|---|---|---|---|---|---|---|
| AWS-44 | All three owners accept the account setup and teardown plans | Ryan, Graham, Luke | none | Done | All three acceptances recorded in the implementation plan, 2026-12-06 | OPS-T11, OPS-T12 |
| AWS-45 | The DB-I04 recovery checkpoint item and its DB-T02 key builder must exist before JDM-T10 deploys the worker (OPS-I05 condition 3) | Luke, Graham, Ryan | none | Blocked | OPS-I05 amendment Accepted 2026-12-06 after PR #72; DB-I04 amendment D accepted 2026-12-07; PR #82 remains open | OPS-I05 |
| AWS-46 | No workflow has run `deploy.yml` on GitHub; Docker and TeX-install steps are untested on a real runner; the TeX install once hung on a CTAN mirror | Ryan | AWS-21 | Not started | PR #61 body | OPS-T06 |
| AWS-47 | Bedrock cost: caps are `cost_cap_*` variables; budget alert not built (OPS-T09) | Ryan | AWS-25a | Not started | | OPS-002, OPS-T09 |
| AWS-48 | SES sandbox: only verified recipients can receive mail; production access is a separate request | Ryan | AWS-08 | Not started | | OPS-008 |
| AWS-49 | Two deploy paths (`discovery.yml` and `deploy.yml`) share one state and lock; use one at a time | Luke, Ryan | AWS-21 | Not started | JDM-Q10 temporary exception | OPS-I01 |
| AWS-50 | Teardown after the course (OPS-T12) awaits account setup and the teardown date | Ryan | AWS-44 | Blocked | OPS-T11 criterion 2 done 2026-12-07; waits on the end of the course and the teardown date (OPS-T12 criterion 1). Ordered checklist prepared in OPS-T12 | OPS-T12 |

## Critical path (2026-12-06)

1. Merge PR #61 (OPS-T06), then set the GitHub repository variables and the `froop-dev` environment (AWS-13, AWS-14).
2. Ryan finishes the manual prerequisites: SES sender, CloudFront key pair, Matcher model and pricing (AWS-06 to AWS-09).
3. Plan, then apply `data` and `ops` through CI (AWS-27 to AWS-29), then store the signing key (AWS-10).
4. Unblock the render queue and the Matcher worker (AWS-20, AWS-25) by agreeing the OPS-I05 amendment.
5. Apply `app`, `ingestion`, `resumes`, then run the smoke test (AWS-31 to AWS-43).
