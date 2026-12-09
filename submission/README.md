# Froop — CS 1660 Final Project

**Group name:** Froop

| Member | Pitt email |
|---|---|
| Luke Campbell | lac405@pitt.edu |
| Ryan Fusco | raf172@pitt.edu |
| Graham Cohick | gmc134@pitt.edu |

Repository: https://github.com/lukeacampbell/Froop

Froop finds new internship postings and builds a tailored one-page LaTeX resume for each match, using only the student's own words. A student uploads one LaTeX resume; Froop splits it into a verbatim *experience bank*, checks the Jobicy engineering job feed every hour, ranks the student's existing bullets for each posting that passes their filters, renders a one-page PDF, and emails it. No resume text is ever rewritten or generated.

## Architecture of the deployed system

Everything runs serverless in AWS `us-east-1`, in one `dev` environment deployed with Terraform from GitHub Actions.

```mermaid
flowchart LR
  student(["Student browser"])
  inbox(["Student inbox"])

  subgraph web["Web app and API"]
    cognito["Cognito<br/>hosted sign-in"]
    cf["CloudFront"]
    site[("S3<br/>React dashboard")]
    apigw["API Gateway<br/>HTTP API + JWT authorizer"]
    api["API Lambda<br/>FastAPI"]
  end

  subgraph bank["Experience bank"]
    uploads[("S3 uploads/<br/>.tex only")]
    parser["Parser Lambda"]
  end

  subgraph jdm["Job discovery and matching"]
    sched["EventBridge Scheduler"]
    scrapeq[/"SQS discovery queue"/]
    scraper["Scraper Lambda"]
    jobicy(["Jobicy public job feed"])
    matchq[/"SQS match queue"/]
    matcher["Matcher Lambda"]
    bedrock["Bedrock<br/>(keyword fallback in dev)"]
  end

  subgraph delivery["Delivery"]
    renderq[/"SQS render queue"/]
    renderer["Renderer Lambda<br/>LaTeX → PDF"]
    resumes[("S3 resume/<br/>PDFs")]
    notifier["Notifier Lambda"]
    ses["SES"]
  end

  ddb[("DynamoDB<br/>single table")]

  student -- sign in --> cognito
  student -- HTTPS --> cf --> site
  student -- "REST + access token" --> apigw --> api --> ddb
  student -- "presigned upload" --> uploads -- "S3 event" --> parser --> ddb

  sched -- hourly --> scrapeq --> scraper -- fetch --> jobicy
  scraper -- "new postings" --> ddb
  sched -- "recovery sweep" --> matcher
  api -- "regenerate" --> matchq
  matcher -- "one job per student" --> matchq --> matcher
  matcher -. rank .-> bedrock
  matcher -- matches --> ddb
  matcher --> renderq --> renderer --> resumes
  renderer -- "instant email" --> notifier
  sched -- "hourly / daily digest" --> notifier --> ses --> inbox
  cf -- "signed resume links" --> resumes
```

Supporting services (not drawn): **ECR** stores one container image per Lambda; **CloudWatch** holds JSON logs, custom metrics, alarms, and a dashboard; **SNS** emails alarms to the team; **Secrets Manager** holds the CloudFront signing key; every SQS queue has a **dead-letter queue** with an alarm.

## Components

| Component | AWS service | What it does |
|---|---|---|
| Sign-in | Cognito | Hosted sign-in page (authorization code flow with PKCE). Issues the access token the dashboard sends with every API request. |
| Dashboard hosting | CloudFront + S3 | Serves the React (Vite, TypeScript) dashboard, and serves resume PDFs through signed URLs that expire after 15 minutes. |
| API front door | API Gateway (HTTP API) | Rejects any request without a valid Cognito token before the API runs; allows browser requests only from the dashboard. |
| API | Lambda (FastAPI + Mangum) | Profile and settings, upload links, the experience bank, feed subscriptions, matches, and resume regeneration. The student's identity always comes from the token, never from the request. |
| Resume uploads | S3 `uploads/` | Private bucket. The browser uploads straight to it with a presigned POST limited to one `.tex` file, 1 MB, 15 minutes. |
| Parser | Lambda | Triggered by each upload. Reads the LaTeX as text (it is never executed), splits each section into roles, bullets, and skills verbatim, and swaps in the new experience bank all at once. |
| Scheduler | EventBridge Scheduler | Starts discovery every hour, a Matcher recovery sweep every hour, the hourly digest, and the daily digest at 13:00 UTC. |
| Scraper | Lambda + SQS | Reads the Jobicy engineering feed page by page and writes each new posting exactly once (conditional writes), plus a "pending" marker for the Matcher. Long passes continue through its queue. |
| Matcher | Lambda + SQS | Turns each pending posting into one job per subscribed student, applies the student's title/location/keyword filters, ranks the student's existing bank items for the posting, creates the match once, and queues a render. Ranks with Bedrock when quota allows; in dev it uses keyword ranking because the course account has no Bedrock quota. Bedrock spend is reserved against hourly and daily caps before every call. |
| Renderer | Lambda (container with TeX) + SQS | Builds a one-page resume from the student's header and the ranked items, using only its own template and allowed commands, prunes until it fits one page, and saves the PDF to S3 as a new generation. |
| Notifier | Lambda + SES | Sends an instant email with the PDF attached, or an hourly or daily digest of signed links. Each match is emailed at most once. |
| Database | DynamoDB | One on-demand table with three indexes holds profiles, settings, experience banks, subscriptions, postings, matches, durable work records, and cost reservations. |

## How requests flow through the system

### 1. Sign in and upload a resume

1. The student signs in on the **Cognito** hosted page; the dashboard (served by **CloudFront** from **S3**) receives an access token.
2. The dashboard calls `GET /me` through **API Gateway**, which verifies the token; the **API Lambda** creates the student's profile and default settings in **DynamoDB** on the first call.
3. `POST /uploads` returns a presigned POST. The browser uploads `resume.tex` directly to **S3 `uploads/`**.
4. The upload event triggers the **Parser Lambda**, which writes each role, bullet, and skill word for word to **DynamoDB** and makes the new bank current.
5. The dashboard's `GET /experience` shows the parsed bank and its status.

### 2. A new job posting becomes an emailed resume

1. Every hour **EventBridge Scheduler** puts a message on the **discovery queue**; the **Scraper Lambda** fetches the **Jobicy** feed and saves each new posting once in **DynamoDB**.
2. The hourly recovery sweep invokes the **Matcher Lambda**, which finds new postings and their subscribers and sends one ranking job per student to the **match queue**.
3. For each job, the Matcher checks the student's filters, ranks their bank items, saves the match (once, even on retries), and puts a render request on the **render queue**.
4. The **Renderer Lambda** compiles the one-page PDF into **S3 `resume/`** and records it on the match.
5. For instant delivery the Renderer invokes the **Notifier Lambda**, which emails the PDF through **SES**. For digests, the Scheduler invokes the Notifier at the top of each hour or at 13:00 UTC, and it emails signed links.
6. In the dashboard, `GET /matches` lists matches and `GET /matches/{postingKey}` returns a fresh **CloudFront** signed link to the PDF.

### 3. Regenerate a resume

`POST /matches/{postingKey}/regenerate` sends a request straight to the **match queue**; the Matcher re-ranks against the current bank and the Renderer writes a new PDF generation. Earlier PDFs are kept.

## Reliability and security

- **Safe retries:** conditional writes stop duplicate postings, matches, and emails; durable work records let the hourly sweep finish anything interrupted; every queue has a dead-letter queue and an alarm.
- **Data isolation:** every item and file is stored under the student's Cognito ID; another student's data reads as not found.
- **Uploaded LaTeX is never executed:** the parser reads it as text, and the Renderer compiles only its own template with shell escape off.
- **Least privilege:** each Lambda has its own IAM role; CI reaches AWS through GitHub OIDC with no stored keys; the only secret is the CloudFront signing key.
- **Privacy in logs:** logs never contain tokens, email addresses, resume text, or job descriptions.

## More detail

- Full architecture, sequence diagrams, and data model: [`planning/architecture/revised-rfc/Froop_final_architecture.md`](../planning/architecture/revised-rfc/Froop_final_architecture.md)
- Developer README (tests, image builds, CI/CD, project status): [`README.md`](../README.md)
- Operating the dev environment: [`infra/README.md`](../infra/README.md), [`infra/RUNBOOK.md`](../infra/RUNBOOK.md)
