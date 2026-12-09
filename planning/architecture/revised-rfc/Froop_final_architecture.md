# RFC 0001: Froop (Final, as built)

| Field | Value |
|---|---|
| Status | Final. Describes the system deployed to dev on 2026-12-09, with Accepted decisions only. |
| Based on | [`Froop_revised_architecture.md`](Froop_revised_architecture.md) (the revised RFC and its Change Log), which started from `architecture/inputs/Froop_inital_architecture.pdf` (RFC 0001, 2026-11-03) |
| Repository | https://github.com/lukeacampbell/Froop |
| Last updated | 2026-12-09 |

This document is the clean, final edition of the revised RFC. The revised RFC keeps the full decision history (its Change Log names every decision and the sections it changed); this one states only what the system **is** now, and draws it. Where the two differ, the revised RFC's history explains why, and the code plus each area's `architecture.md` remain the source of truth.

**What changed since the submitted RFC, in one paragraph:** discovery moved from a multi-provider scraper to one public JSON feed (Jobicy, JDM-013); resumes are LaTeX only and parsed by section without an LLM (EB-001, EB-003); ranking runs in one call per posting (JDM-005) and, because the course account has no Bedrock quota, deployed dev ranks by keyword (`MATCHER_RANKER=lexical`, JDM-017 Option A); only a `dev` environment is deployed (OPS-013); instant emails attach the PDF while digests carry signed links (DEL-004).

---

## Team

| Name | Pitt username | GitHub | Owns |
|---|---|---|---|
| Luke Campbell | lac405 | lukeacampbell | Job discovery and matching |
| Ryan Fusco | raf172 | rfusco | Experience bank and delivery (resumes) |
| Graham Cohick | gmc134 | GMCohick424 | Web app and API |

The database and build-and-operation areas are shared by all three; Ryan coordinates (SYS-Q01/02).

## Summary

Froop finds new internship and job postings and builds a tailored one-page resume for each match from the student's own words.

- **Upload:** a student uploads one LaTeX (`.tex`) resume (Jake's Resume template). Froop splits it by section into an *experience bank* of verbatim roles, bullets, and skills plus the header block. A new upload replaces the bank; the student chooses whether existing matches regenerate.
- **Discovery:** every hour Froop reads the public Jobicy engineering feed. Students subscribe to that feed and set title, location, and keyword filters.
- **Tailoring:** for each new posting that passes a student's filters, the Matcher ranks the student's existing bank items by relevance **without changing a word**, and the Renderer fits the best ones onto one page.
- **Results:** an instant email with the PDF attached, or an hourly/daily digest of signed links; every match and every resume generation stays browsable in the dashboard.

## Goals and Non-Goals

**Goals**
1. Repeat discovery and retry the same Jobicy posting without duplicate postings, matches, or emails.
2. Subscribe to the Jobicy feed and receive matches that pass the student's filters.
3. Upload a LaTeX resume and see it split into bullets that match the original text exactly.
4. Get a one-page PDF resume for each job match.

**Non-Goals:** no mobile app; no AI-written resume text; no student-added private job boards; no self-service account deletion (the team deletes data on request, SYS-Q05); no production environment (OPS-013).

---

## Architecture

### System overview

```mermaid
flowchart LR
  student(["Student browser"])
  inbox(["Student inbox"])

  subgraph web["Web app and API"]
    cognito["Cognito<br/>hosted UI, PKCE"]
    cf["CloudFront<br/>dashboard + signed resume links"]
    site[("S3 web bucket<br/>React dashboard")]
    apigw["API Gateway<br/>HTTP API + JWT authorizer"]
    api["API Lambda<br/>FastAPI + Mangum"]
  end

  subgraph bank["Experience bank"]
    uploads[("S3 uploads/<br/>.tex only")]
    parser["Parser Lambda<br/>LaTeX section parser"]
  end

  subgraph jdm["Job discovery and matching"]
    sched["EventBridge Scheduler"]
    scrapeq[/"SQS discovery + DLQ"/]
    scraper["Scraper Lambda<br/>Jobicy worker"]
    jobicy(["Jobicy public feed"])
    matchq[/"SQS match + DLQ"/]
    matcher["Matcher Lambda<br/>filter + rank"]
    bedrock["Bedrock<br/>(lexical fallback in dev)"]
  end

  subgraph delivery["Delivery"]
    renderq[/"SQS render + DLQ"/]
    renderer["Renderer Lambda<br/>TeX image, 1 page"]
    resumes[("S3 resume/<br/>PDF per generation")]
    notifier["Notifier Lambda<br/>instant / hourly / daily"]
    ses["SES"]
  end

  ddb[("DynamoDB<br/>single table")]

  student -- sign in --> cognito
  student -- HTTPS --> cf --> site
  student -- "REST + access token" --> apigw --> api
  api --> ddb
  api -- presigned POST --> student
  student -- upload .tex --> uploads
  uploads -- ObjectCreated --> parser --> ddb
  parser -. leftover sections .-> bedrock

  sched -- "hourly :17" --> scrapeq --> scraper
  scraper -- fetch --> jobicy
  scraper -- "postings + pending rows" --> ddb
  sched -- "recovery :47" --> matcher
  api -- regenerate --> matchq
  matcher -- "fan out work" --> matchq --> matcher
  matcher -. rank .-> bedrock
  matcher -- "matches" --> ddb
  matcher --> renderq --> renderer
  renderer --> resumes
  renderer --> ddb
  renderer -- "instant: async invoke" --> notifier
  sched -- "digest :00 / 13:00 UTC" --> notifier
  notifier --> ses --> inbox
  cf -- "signed URL (OAC)" --> resumes
```

The draw.io version of the same system, kept for the area diagrams, is [`architecture.png`](architecture.png) (source [`architecture.drawio`](architecture.drawio)).

### Components

| Component | What it does | Owner |
|---|---|---|
| **Cognito user pool** | Hosted sign-in, authorization code flow with PKCE (WEB-002). Self sign-up is an environment setting (WEB-004). | Web |
| **CloudFront + S3 web bucket** | Serves the React dashboard (Vite, TypeScript, oidc-client-ts; WEB-014) and, through Origin Access Control, signed resume links that expire after 15 minutes (WEB-007). | Web |
| **API Gateway (HTTP API)** | Validates the Cognito access token before the API runs; CORS only for the dashboard origin (WEB-010). | Web |
| **API Lambda** | FastAPI behind Mangum. Takes the student ID only from the token's `sub` (WEB-005). Profile, settings, uploads, experience bank, subscriptions, matches, regeneration. | Web |
| **S3 `uploads/`** | Private. A presigned POST fixes the key, content type, a 1 MB limit, and a 15-minute expiry (EB-018). | Experience bank |
| **Parser Lambda** | Triggered by the S3 upload. Reads LaTeX as text, never runs it (EB-009, EB-026); splits Jake's Resume entries into verbatim items and swaps the bank in with one pointer switch (EB-008). Only leftover sections would go to Bedrock (EB-003). Failed invocations go to a DLQ (EB-021). | Experience bank |
| **EventBridge Scheduler** | Discovery at minute 17 each hour, Matcher recovery at minute 47, hourly digest at minute 0, daily digest at 13:00 UTC. | Discovery / Delivery |
| **Scraper Lambda + discovery queue** | Container worker for the Jobicy engineering feed (JDM-014). Leases the source, follows the cursor, writes new postings and a pending row per new posting in conditional transactions, continues long passes through SQS. | Discovery |
| **Matcher Lambda + match queue** | Fans each pending posting out to subscribers as durable WORK items, filters by settings, ranks the student's bank IDs once per posting (JDM-005), creates the match once (conditional put), and hands a render request to the render queue. Ranker is configurable: `bedrock` or `lexical` (JDM-017); dev runs `lexical`. Bedrock spend is reserved first through `froop_budget` (JDM-006, JDM-I04). | Discovery (Ryan contributes) |
| **Renderer Lambda + render queue** | The only image with TeX. Builds the resume from the student's header and verbatim LaTeX source in its own template, with only allowed macros and shell escape off (DEL-002, DEL-023); prunes to fit one page (DEL-005); writes `g{generation}.pdf`. For instant delivery it invokes the Notifier (DEL-021). | Delivery |
| **Notifier Lambda + SES** | Instant emails with the PDF attached; hourly and daily digests with signed links (DEL-004), claimed once per window (DEL-027). SES stays in the sandbox with verified recipients (OPS-008). | Delivery |
| **DynamoDB (single table)** | Every piece of app state, on demand, three GSIs, TTL on postings (DB-001, DB-I01 to DB-I05). | Database (shared) |
| **ECR, CloudWatch, SNS, Secrets Manager** | Seven image repositories; JSON logs and EMF metrics through `froop_logging`, alarms and a dashboard; alarm emails; the CloudFront signing key (the only secret). | Build and operation (shared) |

### Flow 1: sign in and upload a resume

```mermaid
sequenceDiagram
  autonumber
  actor S as Student
  participant C as Cognito
  participant G as API Gateway
  participant A as API Lambda
  participant D as DynamoDB
  participant U as S3 uploads/
  participant P as Parser Lambda

  S->>C: Sign in (code flow + PKCE)
  C-->>S: Access token
  S->>G: GET /me (Bearer token)
  G->>A: Verified request (sub from token)
  A->>D: Create Profile + Settings on first call
  S->>G: POST /uploads {regenerate?}
  A->>D: Upload record (awaiting_file) [+ regeneration WORK]
  A-->>S: Presigned POST (1 MB, 15 min, .tex)
  S->>U: Upload resume.tex
  U->>P: ObjectCreated event
  P->>D: Verbatim items under new docId, then switch current pointer
  S->>G: GET /experience
  A-->>S: Bank items + status parsed
```

### Flow 2: discovery to a tailored resume in the inbox

```mermaid
sequenceDiagram
  autonumber
  participant E as Scheduler
  participant Q1 as SQS discovery
  participant SC as Scraper
  participant J as Jobicy feed
  participant D as DynamoDB
  participant M as Matcher
  participant Q2 as SQS match
  participant Q3 as SQS render
  participant R as Renderer
  participant S3 as S3 resume/
  participant N as Notifier
  participant SES as SES

  E->>Q1: Hourly tick (:17)
  Q1->>SC: Discovery message
  SC->>J: Fetch pages (cursor)
  SC->>D: New postings + PENDING rows (conditional, idempotent)
  E->>M: Recovery sweep (:47)
  M->>D: Read pending postings + subscribers
  M->>D: One WORK item per subscriber
  M->>Q2: Rank work
  Q2->>M: Rank work
  M->>D: Filter by settings, rank bank IDs, put match once
  M->>Q3: Render request (ranked IDs, generation)
  Q3->>R: Render request
  R->>S3: g{n}.pdf (one page)
  R->>D: Match resume state
  alt instant delivery
    R->>N: Async invoke
    N->>SES: Email with PDF attached
  else hourly / daily digest
    E->>N: Digest window (:00 or 13:00 UTC)
    N->>SES: Digest with signed links
  end
```

Retries are safe at every step: conditional puts block duplicate postings and matches, WORK items and leases make the Matcher resumable, and each queue has a dead-letter queue with an alarm.

### Flow 3: regenerate one resume

`POST /matches/{postingKey}/regenerate` (with an `Idempotency-Key`) stores a regeneration command and sends it to the match queue at once (OPS-Q16); the recovery sweep picks it up if the send fails. The Matcher re-ranks against the current bank and the Renderer writes the next generation. Regeneration never sends an email.

---

## Data model

### DynamoDB (single table, on demand)

```mermaid
flowchart TB
  subgraph USER["PK = USER#{sub}"]
    p["PROFILE"]
    s["SETTINGS"]
    doc["DOC#... upload, header, roles, bullets, skills"]
    sub["SUB#{sourceId}"]
    m["MATCH#{postingKey}"]
  end
  subgraph SRC["PK = SOURCE#jobicy.engineering"]
    meta["META (catalog, health)"]
    disc["DISCOVERY (checkpoint, lease)"]
    pend["PENDING#{postingKey}"]
  end
  subgraph POST["PK = POSTING#jobicy.{id}"]
    pm["META (title, company, description, apply URL; 30-day TTL)"]
  end
  subgraph COST["PK = COST#{hour}"]
    c["Bedrock reservations"]
  end
  pend -.-> pm
  m -.-> pm
  sub -.-> meta
```

| Index | Holds |
|---|---|
| GSI1 | Catalog sources, source subscribers, and a source's postings by publish time (DB-I01/I04) |
| GSI2 | Matches waiting for the next hourly or daily 13:00 UTC digest window (DB-I03, DEL-020) |
| GSI3 | A student's matches by created date, newest first |

Every key is built by `libs/froop_keys` (DB-T02); tests build the table from `infra/modules/data/table.json`. Key rules:

- **Experience items** store both exact LaTeX `source` and plain `text` (EB-012); a new upload is written under its own `docId` and becomes current in one pointer switch (EB-008).
- **Upload status:** `awaiting_file`, `pending`, `parsed`, `parsed_with_unclassified`, `failed` (also after 10 minutes stuck), `expired`, or `none` (EB-019, EB-021).
- **Postings** expire 30 days after last seen; readers check expiry before TTL deletes them. **Matches never expire.**
- **Durable work:** WORK records, recovery checkpoints, and cost reservations make every async step resumable (DB-I04).
- **Defaults on first `GET /me`:** daily delivery, title filter `intern`, filter lists of at most 20 terms of 1–60 characters (DB-I05).

### S3

| Prefix | Holds |
|---|---|
| `uploads/{sub}/{docId}.tex` | The uploaded resume; triggers the parser |
| `resume/{sub}/{postingKey}/g{generation}.pdf` | One PDF per render; never overwritten; kept while the match exists (DEL-007, DEL-009) |
| web bucket | The built dashboard |

All buckets are private; resumes are reached only through CloudFront signed URLs.

---

## API

The API serves one catalog feed, `jobicy.engineering` (WEB-015). Every route except `/health` needs a Cognito access token.

| Method | Path | Description |
|---|---|---|
| GET | `/health` | Health check (no auth) |
| GET / PUT | `/me` | Profile and settings; first GET creates them; PUT replaces settings whole and validates them (WEB-008) |
| POST | `/uploads` | Presigned POST for one `.tex` file, with the "regenerate existing matches?" choice (EB-019, WEB-013) |
| GET / DELETE | `/experience` | List the bank with upload status / delete the bank and the uploaded file |
| GET | `/sources` | The Jobicy feed and whether the student is subscribed |
| POST / DELETE | `/subscriptions/{sourceId}` | Subscribe / unsubscribe |
| GET | `/matches` | Matches, newest first, paginated (WEB-006) |
| GET | `/matches/{postingKey}` | One match, delivery state, signed link to the current resume, earlier generations |
| PUT / DELETE | `/matches/{postingKey}/applied` | Mark / unmark applied |
| POST | `/matches/{postingKey}/regenerate` | Regenerate one resume (`Idempotency-Key` required) |

Errors: **401** bad token (API Gateway), **400** invalid input, **404** not found or another student's, **409** already subscribed or regeneration already running.

---

## Infrastructure, CI/CD, and operations

```mermaid
flowchart LR
  dev(["Developer"]) -- PR --> gh["GitHub"]
  gh -- "ci.yml: lint, tests, terraform validate/test, plan, image builds" --> checks{{"8 required checks"}}
  checks -- squash merge to main --> deploy["deploy.yml"]
  deploy -- "OIDC role (no keys)" --> aws["AWS us-east-1"]
  deploy -- "changed images" --> ecr[("ECR, 7 repos")]
  deploy -- "terraform apply envs/dev" --> tf["Modules: data, app, resumes, ingestion, ops"]
  deploy -- "build web/, sync" --> webb[("S3 web bucket")]
  smoke["smoke.yml<br/>scripts/smoke_dev.py"] --> aws
```

- **Terraform** (1.10+, native S3 state locking, OPS-001). A one-time `infra/bootstrap` creates the state bucket, the GitHub OIDC provider, CI roles, and ECR repositories. Modules: `data` (table, buckets, signing key), `app` (Cognito, API, CloudFront), `resumes` (parser, Renderer, Notifier, digest schedules), `ingestion` (scraper, Matcher, queues, schedules), `ops` (dashboard, alarms, SNS), plus a shared `lambda_role`. Only `envs/dev` exists (OPS-013). Everything is in `us-east-1` (OPS-006).
- **Images.** Every Lambda is a container image built `FROM` one shared base (`libs/froop_runtime`), tagged with the commit SHA; the Renderer is the only image with TeX (OPS-003/011).
- **CI/CD.** Every change goes through a PR (OPS-016 amendment E). `deploy.yml` deploys dev on every push to `main` through the protected `froop-dev` environment. `smoke.yml` runs the end-to-end smoke test, including a headless-browser pass over the dashboard (OPS-T14, OPS-T19).
- **Cost controls.** Bedrock caps of $1 per user-hour, $5 per platform-hour, and $1.50 per platform-day, reserved before every call (OPS-002/009/010, JDM-I04), and a $50 monthly AWS budget alert. Alerts do not stop spending.
- **Observability.** Every Lambda logs JSON through `froop_logging` and emits EMF metrics (postings found, matches, PDFs rendered, emails sent, `BedrockSpendMicroUsd`, `DeferredWork`; JDM-016, OPS-Q15). Alarms on every DLQ, Lambda errors, API 5xx, scrape failures, Bedrock spend, and SES bounces email the team through SNS. Logs never contain tokens, email addresses, resume text, job descriptions, or prompts (OPS-I04).

## Security

- **Identity:** a student is their Cognito `sub`, taken from the verified token and never from the request (WEB-005). Every item and object is stored under it; another student's record reads as not found.
- **Links:** upload links allow one file in the student's own folder; resume links are CloudFront signed URLs that expire after 15 minutes.
- **Uploaded LaTeX is never run.** The parser reads it as text and rejects dangerous commands in the body; the Renderer compiles only its own template with allowed macros and shell escape off (EB-009, EB-026, DEL-002, DEL-023).
- **IAM:** one least-privilege role per Lambda; the Renderer may invoke only the Notifier (DEL-021). CI reaches AWS only through OIDC.
- **Secrets:** the only secret is the CloudFront signing key, in Secrets Manager, readable only by the API and the Notifier.

## Status at submission (2026-12-09)

- All 71 active tasks across the six areas are Done; 50 of 51 deploy-tracker steps are Done (see the root [README](../../../README.md) Project status).
- The live smoke test proves sign-in, upload and parse, keyword-ranked matching, one-page rendering behind a signed link, instant and digest email, regeneration, DLQ redrive, and bank deletion.
- **Known limits:** the course account has no Bedrock quota, so dev ranks by keyword (`lexical_v1`); Jobicy is remote-only with a publication delay and a seven-day window, and an absent posting is never treated as closed (JDM-Q07); SES is in the sandbox. Teardown (OPS-T12) is deferred until after grades.

## Alternatives considered

- **Fargate** instead of Lambda: rejected; the work is bursty and idle most of the day.
- **Multiple providers and LLM page extraction** (JDM-001): replaced by one public JSON feed (JDM-013); no browser or extraction model is needed.
- **PDF, DOCX, and TXT resumes** (EB-001): rejected; a deterministic LaTeX parser keeps text verbatim with little or no LLM use.
- **An external LLM API** when Bedrock had no quota (JDM-017 Option B): declined; it would add a secret and send student data to a third party.

## AI usage

Claude was used to brainstorm ideas, explain the chosen AWS services, draw the architecture diagrams, and, under each owner's review, help write code, tests, and planning documents.
