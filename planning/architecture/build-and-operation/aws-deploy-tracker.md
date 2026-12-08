# Froop AWS deploy tracker

**Purpose.** The single living checklist of everything needed to get Froop working on AWS dev (`us-east-1`, one environment, OPS-013) by the project deadline, **2026-12-09**. It is the status companion to the OPS-T10 manual-steps runbook: the runbook says *how*, this file says *where we are*.
**Last updated:** 2026-12-07 night (Ryan, read-only: AWS-20, AWS-27 and AWS-33 verified Done after Deploy run 47964049293; smoke test AWS-38 to AWS-43 not run: the dashboard app client allows only SRP auth, no password flow, so no API token could be minted from the CLI); 2026-12-07 night (JDM-T10 PR #118: updated AWS-15, AWS-20, AWS-25, AWS-27, AWS-33, AWS-39, AWS-40 and Critical path for Matcher handler/image/render queue awaiting merge and dev apply); 2026-12-07 late evening (AWS-12 after #81 merged; AWS-48 checked read-only against SES); 2026-12-07 evening (reconciled after #88, #95, #79, #90, #97 and #98: AWS-12, AWS-22, AWS-23, AWS-25a, AWS-30 and AWS-47 changed); 2026-12-07 (reconciled after #83, #87, #50 and #51: AWS-25, AWS-25a, AWS-30, AWS-35, AWS-39, AWS-40 and AWS-47 changed); 2026-12-07 (Ryan Fusco, for Graham Cohick, re-checked AWS-09 and AWS-31 against AWS read-only); 2026-12-06 (Luke Campbell verified AWS-14 and updated AWS-44 and AWS-50; other rows retain evidence from `main` at commit fd9e2e7, PRs and workflow runs via `gh`, and the task statuses in the area plans). Nothing here was re-checked against AWS itself unless a row says so.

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
| AWS-12 | Runbook written in `infra/` (OPS-T10) and followed from a fresh clone | Ryan | AWS-01 to AWS-11 | In progress | Runbook `infra/RUNBOOK.md` merged to `main` in PR #81 (2026-12-07, step 12 deletion order fixed before merge); steps for AWS-09, AWS-10, AWS-29, AWS-31 and AWS-34 are marked already done on dev. Not yet followed from a fresh clone by a teammate (criterion 2) | OPS-T10 |

## 2. GitHub settings

| ID | Step | Owner | Depends on | Status | Evidence | Source |
|---|---|---|---|---|---|---|
| AWS-13 | Restrict froop-dev to main and require account-owner review | Luke | AWS-26 | In progress | The 2026-12-07 GitHub check found the main-only policy active and no required reviewer. The bootstrap runbook calls for both. | OPS-T11 c5, bootstrap README |
| AWS-14 | Repository variables: `AWS_ACCOUNT_ID`, `AWS_REGION` (`us-east-1`), `AWS_DEPLOY_ROLE_ARN`, `AWS_PLAN_ROLE_ARN`, `TF_STATE_BUCKET`, `FROOP_PERMISSIONS_BOUNDARY_ARN`, `FROOP_TABLE_NAME`, `SCRAPER_ECR_REPOSITORY_URL` (they must be repository variables, not environment-only, because the plan job runs in no environment) | Luke, from Ryan's `terraform output` | AWS-26 | Done | All repository variables set, including `AWS_PLAN_ROLE_ARN` (2026-12-07) | OPS-T11 c5, OPS-T06 |
| AWS-15 | Optional repository variable `TF_VARS_JSON` (one JSON line: `ses_sender_address`, `bedrock_pricing`, parser settings) | Ryan | AWS-06 to AWS-08 | In progress | TF_VARS_JSON set 2026-12-06 with `bedrock_model_matcher`, `bedrock_pricing`, `bedrock_pricing_version`, `ses_sender_address`. JDM-T10 drops `var.render_queue` (`render_queue` comes from `module.ingestion[0]` outputs per OPS-Q14, so drop `render_queue` from `TF_VARS_JSON` after merge); confirm any parser settings before first `resumes` apply | OPS-T06 |
| AWS-16 | Required CI checks, main protection and squash-only merges | Luke | PR #61 merged | Not started | Verified 2026-12-07: main is unprotected, no rulesets, and GitHub allows merge commits and rebases. Configure enforcement while preserving the agreed planning workflow. | OPS-T06 c4, OPS-T13 |
| AWS-17 | OIDC roles `froop-github-deploy` (main, `froop-dev`) and `froop-github-plan` (PRs) trust `lukeacampbell/Froop` | Ryan | none | Done | Both roles also trust the immutable subject `lukeacampbell@174220044/Froop@1445053829` (PR #78, bootstrap applied 2026-12-07) | OPS-T02, OPS-T11 c5 |

## 3. Code that must merge before the first apply

| ID | Step | Owner | Depends on | Status | Evidence | Source |
|---|---|---|---|---|---|---|
| AWS-18 | Data, ops skeleton, app, ingestion, resumes modules composed in `infra/envs/dev` | Ryan | none | Done | PR #59 (resumes) and earlier OPS-T03/T04 PRs merged on `main`; Terraform tests run with mocked providers only | OPS-T03, OPS-T04 |
| AWS-19 | Shared base image and SHA-tagged image builds | Ryan | none | Done | PR #57 merged | OPS-T05 |
| AWS-20 | Render queue wiring (`module.ingestion` outputs wired to `module.resumes` per OPS-Q14) | Luke (JDM-T10), Ryan | OPS-Q14 | Done | Verified read-only 2026-12-07 (Ryan): after Deploy run 47964049293 (JDM-T10, #118) the `froop-dev-render` queue and `froop-dev-render-dlq` exist, and the renderer Lambda has an enabled SQS event-source mapping; no `var.render_queue` input is needed | OPS-Q14, JDM-T10 |
| AWS-21 | `ci.yml` remainder (lint, Terraform checks, plan with the read-only role, image builds, TeX tests) and `deploy.yml` | Ryan | AWS-19 | Done | PR #61 merged 2026-12-07; fixes #78, #80, #89 (images built without provenance/SBOM for Lambda) | OPS-T06 |
| AWS-22 | Parser Lambda wiring (EB-T07) | Ryan | none | In progress | PR #32 merged; `tests/parser.tftest.hcl` runs in CI's Terraform job and passed on `main` (CI at a8dd9ce, 2026-12-07); the parser isn't deployed until `resumes` is composed (AWS-20, AWS-33) | EB-T07 |
| AWS-23 | Renderer, Notifier, digest schedules (DEL-T07) | Ryan | none | In progress | PR #40 merged; `tests/delivery.tftest.hcl` (7 mocked checks) runs in CI's Terraform job and passed on `main` (CI at a8dd9ce, 2026-12-07); not deployed until `resumes` is composed (AWS-20, AWS-33) | DEL-T07 |
| AWS-24 | App module: Cognito, API Gateway, API Lambda, CloudFront (WEB-T02 to T04) | Graham | none | Done | PRs #9, #30, #31 merged; applied to dev by Deploy run 47729581038 (2026-12-07) | WEB-T02, T03, T04 |
| AWS-25 | Ingestion module and scheduled Matcher recovery worker (JDM-T10) | Luke | Matcher prerequisites | In progress | The recovery page (#72), checkpoint builder (#82), ranking (#50), backfill (#51), match creation (#105) and render handoff (#117) are merged. JDM-T10 implements the Matcher handler, container image, render/match queues and recovery schedule; awaiting merge and deployed dev verification | OPS-I05, JDM-T10 |
| AWS-25a | OPS-T08 (logging helper, dashboard, alarms) and OPS-T09 (budget alert) | Shared | none | Done | OPS-T09 merged (#83, Done) and applied to dev 2026-12-07. OPS-T08 helper, dashboard and Bedrock cap alarms merged (#88) and applied by Deploy run 47906073571 (2026-12-07). OPS-T08 itself stays `In Progress` only for services adopting the helper (PR #93 open, OPS-Q15 Proposed) | OPS-T08, OPS-T09 |

## 4. Terraform applies, in order

Applies go through CI only, except bootstrap (OPS-T11 criterion 4). `discovery.yml` is the interim manual deploy for the Jobicy path (JDM-Q10) and shares the same state and lock.

| ID | Step | Owner | Depends on | Status | Evidence | Source |
|---|---|---|---|---|---|---|
| AWS-26 | `infra/bootstrap`: state bucket, CI roles, boundary, 7 ECR repositories | Ryan | AWS-01 | Done | Applied 2026-12-03, state moved into the bucket, second plan shows no changes, lock check passed. Re-applied 2026-12-07 from PR #113's branch (`froop-boundary` gains `dynamodb:Scan` and `bedrock:CountTokens` for the Matcher, JDM-T10/JDM-T06): plan was 1 in-place change, a second plan showed no changes. Until #113 merges, bootstrap state is ahead of `main` | OPS-T02 |
| AWS-27 | Build and push images to ECR (api, scraper, parser, renderer, notifier, matcher) | CI | AWS-14, AWS-21 | Done | Deploy run 47729581038 (2026-12-07) pushed api, scraper, parser, renderer and notifier; Deploy run 47964049293 (JDM-T10, #118, commit 0023d0b) pushed `froop-matcher` (image tag 0023d0b present in ECR, read-only check 2026-12-07). No separate dispatcher exists per OPS-I05 amendment B | OPS-T05, OPS-T06 |
| AWS-28 | Plan `infra/envs/dev` with the read-only role and read the result | Ryan | AWS-14, AWS-21 | Done | The read-only plan for dev passed in PR #80's CI (2026-12-07) | OPS-T06 |
| AWS-29 | Apply `data` (table, buckets, signing-key secret) and `ops` (topic, budget) | CI via `deploy.yml`, approved by the account owner | AWS-13, AWS-14, AWS-28 | Done | Deploy run 47729581038 (2026-12-07): table, uploads/resumes/static-site buckets, signing-key secret and the alarm topic exist. Checked read-only 2026-12-07: the table matches `table.json` (GSI1 to GSI3, TTL, on-demand, deletion protection on); all three buckets block public access; the resumes and static-site buckets are read only through CloudFront OAC; the secret policy admits only the api and notifier roles (OPS-T04, OPS-T07) | OPS-T04, OPS-T07 |
| AWS-30 | Apply `ops` alarms and budget (needs `alarm_email_addresses`) | CI | AWS-29, OPS-T08, OPS-T09 | Done | Deploy run 47896991395 (#83, 2026-12-07) applied the monthly budget and the alarm topic policy (2 added, 0 changed). Deploy run 47906073571 (2026-12-07, for 22a404e from #88) applied "3 added, 2 changed": the `froop-dev` dashboard and the hourly and daily Bedrock cap alarms | OPS-T08, OPS-T09 |
| AWS-31 | Apply `app` (needs the API image and `signing_public_key.pem`) | CI | AWS-09, AWS-27, AWS-29 | Done | Deploy run 47729581038 (2026-12-07): user pool, API Lambda and CloudFront created; the dashboard URL returns 200. 2026-12-07 read-only checks against WEB-T02 to T04's criteria: WEB-T02 and WEB-T03 Done; WEB-T04 waits only on a signed URL returning a PDF (AWS-41), since unsigned and wrongly signed `resume/*` requests already get 403 | WEB-T02 to T04 |
| AWS-32 | Apply `ingestion` (needs the scraper image; `schedule_enabled` stays false until the smoke test) | CI or `discovery.yml` | AWS-27, AWS-29 | Done | Applied by Deploy run 47729581038 (2026-12-07): scraper Lambda, discovery queue and DLQ; the hourly schedule exists and is disabled | JDM-T10, JDM-Q10 |
| AWS-33 | Apply `resumes` (parser, Renderer, Notifier; needs render queue outputs from `ingestion`, `ses_sender_address`, images) | CI | AWS-20, AWS-27, AWS-31 | Done | Deploy run 47964049293 (2026-12-07, 0023d0b) applied `resumes`: read-only check 2026-12-07 shows Lambdas froop-dev-{api,parser,renderer,notifier,scraper,matcher} Active (image packages), event-source mappings Enabled for renderer, scraper and matcher, queues froop-dev-{discovery,match,render} and their DLQs plus parser-dlq exist, schedules jobicy-hourly, matcher-recovery-hourly, digest-daily and digest-hourly all DISABLED. Matcher env still shows MATCHER_MAX_INPUT_TOKENS=8000 until PR #119 (raises to 48000) merges and deploys | EB-T07, DEL-T07 |
| AWS-34 | Run the catalog seed script | Ryan | AWS-29 | Done | 2026-12-07: one discovery pass sent to the discovery queue; the catalog `META` item and the checkpoint exist, `lastSuccessAt` set, no error, 264 postings stored as the quiet baseline | OPS-T10, JDM-T03 |
| AWS-35 | Dashboard build with dev outputs, sync to the static-site bucket, CloudFront invalidation | CI via `deploy.yml` | AWS-31 | Done | Deploy run 47729581038 (2026-12-07): dashboard built, synced and invalidated; run 47896991395 (2026-12-07) published it again with the version.json check from #87 (success) | WEB-T16 |
| AWS-36 | Turn on schedules (`schedule_enabled`, `digest_schedules_enabled`) | Ryan | AWS-33, AWS-37 | Not started | Both default to false | OPS-T10 |

## 5. End-to-end smoke test

Do these in order on dev after AWS-36's prerequisites; record the date and a one-line result for each (no resume text, emails, or tokens).

| ID | Step | Owner | Depends on | Status | Evidence | Source |
|---|---|---|---|---|---|---|
| AWS-37 | Sign in through Cognito hosted UI; `GET /me`-style call succeeds | Graham | AWS-31, AWS-35 | Done | 2026-12-07: a temporary user signed in through the hosted UI code flow (PKCE); `GET /me` with the access token returned 200; the user and its items were deleted. ID tokens and SRP tokens get 403 by design (`openid` scope, WEB-002) | WEB-I02 |
| AWS-38 | Upload a `.tex` resume; the parser marks it `parsed`; the bank shows in the dashboard | Ryan, Graham | AWS-33, AWS-37 | Not started | | EB-T07, WEB-T06 |
| AWS-39 | Subscribe to the Jobicy feed; discovery runs once; postings appear | Luke | AWS-32, AWS-38 | In progress | 2026-12-07: discovery ran once on dev and stored postings (see AWS-34); enrollment backfill (#51) is merged and JDM-T10 packages it in the Matcher image; deploying and subscribing a student remain | JDM-T10 |
| AWS-40 | Matcher creates a match and a render message; spend is reserved within caps | Luke | AWS-06, AWS-07, AWS-39 | In progress | Ranking (#50), match creation (#105) and render payload handoff (#117) are merged; JDM-T10 adds the Matcher handler, Dockerfile and queues; awaits merge, deploy and live dev verification | JDM-T05, JDM-T06 |
| AWS-41 | Renderer produces a one-page PDF; the dashboard link opens it | Ryan | AWS-33, AWS-40 | Not started | | DEL-T04, WEB-T04 c2 |
| AWS-42 | Email: instant mode sends one email; daily digest sends one with a signed link | Ryan | AWS-08, AWS-41 | Not started | | DEL-T05, DEL-T06 |
| AWS-43 | Delete the bank; confirm data is gone; redrive a DLQ once | Ryan | AWS-38 | Not started | | WEB-012, OPS-T10 |

## 6. Known blockers and risks

| ID | Risk | Owner | Depends on | Status | Evidence | Source |
|---|---|---|---|---|---|---|
| AWS-44 | All three owners accept the account setup and teardown plans | Ryan, Graham, Luke | none | Done | All three acceptances recorded in the implementation plan, 2026-12-06 | OPS-T11, OPS-T12 |
| AWS-45 | Accept the fenced recovery checkpoint and publish its key builder | Luke, Graham, Ryan | none | Done | DB-I04 amendment D accepted on 2026-12-07; key builder and DB-AP26 tests merged in #82. | OPS-I05 |
| AWS-46 | Verify the deploy workflow, Docker image build and Renderer TeX on a GitHub runner | Ryan | AWS-21 | Done | First dev deployment recorded in bbf63e0. Renderer TeX passed on main in run 47725821453 (cfb2946). | OPS-T06 |
| AWS-47 | Bedrock cost: caps are `cost_cap_*` variables; budget alert and cap alarms built (OPS-T09, OPS-T08) | Ryan | AWS-25a | Done | Budget alert applied to dev 2026-12-07 (OPS-T09, #83); its subscribers are the confirmed alarm addresses (AWS-11). Caps stay `cost_cap_*` variables, and the hourly and daily Bedrock cap alarms are applied (run 47906073571, #88) | OPS-002, OPS-T09 |
| AWS-48 | SES sandbox: only verified recipients can receive mail; production access is a separate request | Ryan | AWS-08 | Done | Checked read-only 2026-12-07 (sesv2 get-account, list-email-identities): still in the sandbox as OPS-008 intends (no production access; 200 a day, 1 a second, sending enabled); the `TF_VARS_JSON` sender and all `alarm_email_addresses` are among the 4 verified identities. A demo student must sign up with one of those addresses, or that address is verified first (RUNBOOK step 3) | OPS-008 |
| AWS-49 | Two deploy paths (`discovery.yml` and `deploy.yml`) share one state and lock; use one at a time | Luke, Ryan | AWS-21 | Not started | JDM-Q10 temporary exception | OPS-I01 |
| AWS-50 | Teardown after the course (OPS-T12) awaits account setup and the teardown date | Ryan | AWS-44 | Blocked | OPS-T11 criterion 2 done 2026-12-07; waits on the end of the course and the teardown date (OPS-T12 criterion 1). Ordered checklist prepared in OPS-T12 | OPS-T12 |

## Critical path (2026-12-07 night)

1. Ranking (#50), enrollment (#51), match creation (#105), render handoff (#117) and the OPS-T10 runbook (#81) are merged; merge the JDM-T10 Matcher handler, image and render queue PR.
2. Let `deploy.yml` push `froop-matcher` and apply `ingestion` and `resumes` (`AWS-33`), then verify the parser, Matcher, Renderer and Notifier on dev.
3. Run an end-to-end match, tailored PDF and notification smoke test (`AWS-38` to `AWS-43`), then turn on schedules (`AWS-36`).
4. Verify CI merge enforcement and update `AWS-16` and `AWS-13`.
5. Follow `infra/RUNBOOK.md` from a fresh clone (`AWS-12`).
