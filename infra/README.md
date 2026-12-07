# Deploying the Jobicy discovery slice (JDM-T12)

This implements hourly Jobicy discovery, not resume matching or email delivery.
No AWS resources have been deployed. The schedule defaults to disabled.
The module consumes the team's existing DynamoDB table; it does not create a
second application database. Shared adoption of the Jobicy fields is tracked in
JDM-Q07 / DB-I04 amendment B, and has not been accepted on behalf of teammates.

```mermaid
flowchart LR
  H[Hourly Scheduler: minute 17 UTC] --> Q[SQS discovery queue]
  Q --> L[Scraper Lambda: container]
  L --> J[Jobicy engineering feed]
  L --> D[DynamoDB: checkpoint and postings]
  L -->|bounded run needs continuation| Q
  Q -->|five failed receives| DLQ[Dead-letter queue]
  L --> CW[CloudWatch logs and failure metrics]
  DLQ --> A[Alarm to existing SNS topic]
```

## What the account owner supplies

Root credentials are not needed. An administrator must bootstrap or approve:

1. Your individual SSO access, account ID and region. Run `aws configure sso
   --profile froop-dev`, `aws sso login --profile froop-dev`, and
   `aws sts get-caller-identity --profile froop-dev` to verify your identity.
2. The shared DynamoDB table with string `PK`/`SK` and GSI1 string
   `GSI1PK`/`GSI1SK` (the complete table follows DB-I01, including GSI2/GSI3).
   Keep its deletion protection and normal team backup policy. Do not import or
   recreate the table from this module.
3. The existing scraper ECR repository, SNS alarm topic with confirmed recipients,
   and versioned/encrypted Terraform state bucket. These belong to OPS bootstrap.
   Configure the repository to retain the last 10 scraper images per OPS-004.
   Allow the Lambda service to pull this repository's images, or grant the
   deploy role the repository-policy permissions needed to configure that access.
4. A GitHub OIDC deployment role and the approved `froop-boundary` IAM policy.
   The role needs ECR image publishing; state-bucket access including its `.tflock`;
   table description; and management of this module's `froop-dev-*` Lambda, SQS,
   Scheduler, log groups, alarms and IAM roles/policies. `iam:PassRole` must be
   limited to the worker and Scheduler roles. Runtime permissions are defined
   narrowly in the module; deployment permissions are separate bootstrap work.
5. Enough regional Lambda concurrency for a reservation of 2. If the account's
   quota prevents this, the administrator must resolve it before applying.
6. The team's account-level budget alerts. Concurrency bounds execution, but is
   not a hard dollar cap. No VPC/NAT gateway, Bedrock, SES or secret is required
   for this discovery slice.

The workflow uses GitHub environment `froop-dev`. Its OIDC trust must use:

```json
{
  "StringEquals": {
    "token.actions.githubusercontent.com:aud": "sts.amazonaws.com",
    "token.actions.githubusercontent.com:sub": "repo:lukeacampbell/Froop:environment:froop-dev"
  }
}
```

This is the Condition section of the administrator's trust policy, not an entire
policy. The environment subject replaces a branch subject: configure the GitHub
environment's deployment branch rule to allow **main only**, with an account-owner
reviewer. The workflow itself also refuses deployment from other branches. No
long-lived AWS keys belong in GitHub. The trust setup is documented by the
[official credentials action](https://github.com/aws-actions/configure-aws-credentials).

## GitHub environment configuration

Set these **variables** on `froop-dev`; these identifiers are not credentials:

| Variable | Value from the account owner |
|---|---|
| `AWS_ACCOUNT_ID` | Expected 12-digit development account ID |
| `AWS_REGION` | For example `us-east-1` |
| `AWS_DEPLOY_ROLE_ARN` | OIDC deployment role ARN |
| `SCRAPER_ECR_REPOSITORY_URL` | Full repository URL, without tag or digest |
| `FROOP_TABLE_NAME` | Existing shared table name |
| `FROOP_ALARM_TOPIC_ARN` | Existing SNS alarm topic ARN |
| `FROOP_PERMISSIONS_BOUNDARY_ARN` | Approved boundary policy ARN |
| `TF_STATE_BUCKET` | Existing Terraform backend bucket |

`infra/envs/dev` now composes the whole environment (OPS-T03): the data and ops
modules always, and ingestion once `scraper_image_uri` is set. Its one state key is
`froop/dev/terraform.tfstate`, and it creates the shared table and the alarm topic
itself, so `FROOP_TABLE_NAME` is optional and `FROOP_ALARM_TOPIC_ARN` is no longer
used. Nothing had been deployed under the old `froop/dev/discovery.tfstate` key.

## Review, deploy, and enable

1. Reconcile the local branch with origin/main and have teammates review JDM-Q07
   and the additive schema before merging. This implementation does not claim
   other owners accepted those changes. Existing local changes were preserved.
2. Merge the discovery code/configuration after checks pass. PR checks run the
   Python tests, mocked Terraform plans, and container build without AWS access.
3. In Actions, run **Discovery checks and manual dev deployment** on `main` with
   `deploy=true` and `enable_schedule=false`. This is a real deployment and costs
   accrue for created resources/use. The protected environment gate runs before
   credentials are acquired. The job builds/pushes the container, resolves its
   immutable ECR digest, plans, then applies the discovery resources.
4. Use the AWS console to send this one message to the output discovery queue
   (or ask the account owner if your developer role cannot send messages):

   ```json
   {"schemaVersion": 1, "sourceId": "jobicy.engineering"}
   ```

5. Inspect `/aws/lambda/froop-dev-scraper` logs and the checkpoint described below.
   First traversal should finish with `baselineComplete=true` and all initial
   postings saved without pending work. Continuations are automatic if a run hits its
   page/time limit. Sending the message again within the same UTC hour should
   return `busy_or_cooldown` without another feed traversal.
6. Run the workflow again with `deploy=true`, `enable_schedule=true`. The hourly
   schedule now sends a discovery message at minute 17 UTC. After genuinely new
   jobs arrive, inspect their pending work rows under the source partition.

This manually triggered deployment is a scoped rollout of JDM-T12, not a silent
replacement for the team's future automatic main-branch deployment (OPS-005).
The pipeline has been written, but has not been pushed or executed in GitHub.

## Data and recovery behavior

- Source catalog & health: `PK=SOURCE#jobicy.engineering`, `SK=META`,
  `GSI1PK=CATALOG`, `GSI1SK=SOURCE#jobicy.engineering`. The worker conditionally
  seeds it once if missing without overwriting configuration, transactionally sets
  `lastSuccessAt` and clears `lastErrorCode` on completed traversals, and records
  bounded `lastErrorCode` while holding the lease on failures.
- Checkpoint: `PK=SOURCE#jobicy.engineering`, `SK=DISCOVERY`. It stores the cursor,
  bounded cursor hashes, pass start, baseline status, next-poll bucket, and lease.
- Posting: `PK=POSTING#jobicy.{id}`, `SK=META`, indexed on GSI1 as
  `GSI1PK=SOURCE#jobicy.engineering#POSTINGS`, `GSI1SK={publishedAt}#{postingKey}`
  for both baseline and new postings. `publishedAt` is normalized to canonical UTC
  `YYYY-MM-DDTHH:mm:ssZ` (falling back to `firstSeenAt` with `publishedAtSource=firstSeen`
  if unparseable without failing the page). Attributes include string `jobPostId`,
  `postingKey`, title/company/location/description, Jobicy apply URL and attribution,
  first/last-seen epoch seconds, 30-day rolling TTL `expiresAt = lastSeenAt + 30 days`,
  and `availability=advertised`. Sightings (`lastSeenAt` and `expiresAt`) refresh at most
  once per UTC day per posting; `firstSeenAt` and `publishedAt` never change on replay.
  Readers enforce `expiresAt > now` even before DynamoDB TTL removes expired rows and
  never infer `active` for Jobicy.
- After baseline, query `PK=SOURCE#jobicy.engineering` with sort keys beginning
  with `PENDING#`. Each PendingDiscovery row contains `postingKey` and `createdAt`
  (epoch seconds) and carries no TTL. Matcher must persist downstream work (or record
  terminal `posting_expired` for expired/absent postings) before deleting the row.
- The worker commits up to ten new postings and their pending rows together with
  a lease check. It advances the checkpoint after all chunks commit. On replay,
  existing postings keep their `firstSeenAt`/`publishedAt` and acknowledged work stays deleted.
- For tables that received revision 1 writes, run the pending-work cutover below before starting Matcher.
- First completed traversal establishes a quiet baseline. The cloud baseline
  is independent of local SQLite. No automatic import or reset is performed.
- One fresh pass per UTC-hour bucket avoids skipping an hourly tick because of
  execution duration or scheduler jitter. Incomplete passes resume immediately.
  Normal automated cadence is hourly; a manual trigger near an hour boundary
  may run less than 60 minutes before the next tick.
- Runtime: 120-second hard timeout, 256 MB, max 10 pages/invocation, 180-second
  lease (validated to outlast the Lambda timeout), queue concurrency limit 2 (only one
  lease owner fetches), batch size 1. No new page begins with under 60 seconds left.
  A hard timeout still preserves prior chunks; SQS retries after the lease expires.
  Socket/DNS behavior can exceed application timeouts; Lambda's hard timeout is the final bound.
- SQS visibility is 720 seconds (six times Lambda timeout). Failed records retry,
  then move to the DLQ after five receives. Both hard Lambda errors and returned
  batch failures have alarms, as does DLQ backlog. Logs retain 14 days and contain
  only statuses, `sourceId`, `postingKey` (for new/fallback items), counts, and error types,
  not descriptions or cursors.
- Cursors rejected by the provider or older than 23 hours restart the traversal
  without erasing deduplication. Cycles and >1,000-page traversals fail visibly.
  Seven-day feed gaps can still miss jobs. No absent posting is marked closed;
  status reconciliation remains future work. 30-day `expiresAt` is data retention only,
  never evidence of employer closure. Do not delete checkpoint state or postings as a retry strategy.

If the DLQ grows, inspect safe error types, permissions, provider health and the
checkpoint. Fix the cause, then use the SQS console's redrive action. For a worker
failure, the checkpoint remains retryable. Scheduler delivery failures also land
in this DLQ; inspect their message attributes to identify the source. Resuming
the schedule or sending the standard message can recover a saved checkpoint.

To stop future ticks, deploy with `enable_schedule=false`. This does not cancel
queued work/continuations: disable the Lambda event-source mapping too if an
immediate pause is necessary, and reconcile any console change in Terraform.
Destroy only this discovery state when authorized; it does not delete the shared
table, ECR repository, SNS topic or Terraform bucket. Account cleanup is separate.

### Reconcile legacy Jobicy pending work

Pause the old discovery writer and pending consumers and let in-flight runs finish. Keep them
paused through verification. Run the following from the repository root with the scraper's
Python dependencies and credentials for the intended dev table in us-east-1. Substitute
the deployed table name for TABLE. In PowerShell, set `$env:PYTHONPATH='libs'` once and run each command starting at `python`.

```sh
PYTHONPATH=libs python services/scraper/reconcile_pending.py --table TABLE
PYTHONPATH=libs python services/scraper/reconcile_pending.py --table TABLE --apply
PYTHONPATH=libs python services/scraper/reconcile_pending.py --table TABLE
```

The first and last commands count legacy markers without writing. Each pass makes one
paginated, strongly consistent base-table scan, so its read cost scales with the full
table size. This avoids relying on an eventually consistent index to declare the cutover
complete. Apply requires conditional DynamoDB updates on the legacy posting and pending
row. Each transaction preserves the posting, removes its old marker, and creates or
retains the matching pending row. A conflicting row causes the transaction to fail.
After interruption, rerun apply. Previously committed conversions are skipped. Once
the final pass reports zero legacy markers, use the revision 2 writer and consumer.

## Matcher, recovery sweep, and render queue (JDM-T10)

`infra/modules/ingestion/` also provisions:

- `froop-dev-match` / `froop-dev-match-dlq` (JDM-I02): 720s visibility (`6 x 120s` Lambda timeout), maxReceiveCount 5, alarm to SNS topic. Consumed by the Matcher Lambda (`froop-dev-matcher`) with `batch_size = 1`, `ReportBatchItemFailures`, and `maximum_concurrency = 2`.
- `froop-dev-render` / `froop-dev-render-dlq` (JDM-I03 / OPS-Q14): `visibility_timeout_seconds >= 6 * var.renderer_timeout_seconds` (960s default), maxReceiveCount 5, exported as `render_queue_arn`, `render_dead_letter_queue_name`, and `render_queue_visibility_timeout_seconds` into `module.resumes`.
- Hourly Matcher recovery (`cron(47 * * * ? *)`, UTC, disabled by default until `schedule_enabled = true`): Scheduler triggers `froop-dev-matcher` directly with `{"schemaVersion":1,"task":"matcher_recovery"}`, retrying twice within 3600s onto `froop-dev-matcher-recovery-schedule-dlq`. Lambda async retries twice with on-failure destination `froop-dev-matcher-recovery-async-dlq`.
- Recovery checkpoint (`PK=SYSTEM#JDM`, `SK=RECOVERY#matcher`): claims an exclusive fenced lease (`MATCHER_RECOVERY_LEASE_SECONDS >= 180`), scans at most `MATCHER_RECOVERY_PAGE_SIZE <= 100` items per page up to `MATCHER_RECOVERY_MAX_PAGES` stopping before the final `MATCHER_RECOVERY_RESERVE_MS >= 15000` checkpoint reserve, drains pending Jobicy discoveries, and clears `lastEvaluatedKey` when a full sweep finishes.
- DLQ redrive: inspect safe error logs/metrics in `/aws/lambda/froop-dev-matcher` (`Froop/Matcher`), fix the underlying configuration (e.g. `BEDROCK_PRICING`, `BEDROCK_MODEL_MATCHER`) or transient outage, then redrive `froop-dev-match-dlq` to `froop-dev-match` (or `froop-dev-render-dlq` to `froop-dev-render`) via the SQS console. For recovery DLQ messages, verify the checkpoint item is healthy and let the next minute-47 tick or a manual `{"schemaVersion":1,"task":"matcher_recovery"}` invoke resume cleanly.

## Local validation

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r services/scraper/requirements-dev.txt
$env:PYTHONPATH = "libs"
python -m unittest discover -s services/scraper -p "test_*.py"
terraform fmt -check -recursive infra
terraform -chdir=infra/envs/dev init -backend=false
terraform -chdir=infra/envs/dev validate
terraform -chdir=infra/envs/dev test
terraform -chdir=infra/modules/ingestion init -backend=false
terraform -chdir=infra/modules/ingestion test
docker build --platform linux/amd64 -f services/scraper/Dockerfile -t froop-discovery-test .
```

All Python tests run against Moto or fakes; Terraform tests use a mocked provider.
No credentials are required for these checks. Terraform init downloads providers.
After branch separation (2026-12-01): 32 Jobicy-branch Python tests pass, Terraform validate passes, and both mocked
plan runs pass. Docker build is not locally verified because the daemon is not
running; the workflow enforces it before deployment. No real AWS plan/apply or
deployed integration test has run.

References: [DynamoDB transaction limits](https://docs.aws.amazon.com/amazondynamodb/latest/developerguide/transaction-apis.html),
[SQS/Lambda retry configuration](https://docs.aws.amazon.com/lambda/latest/dg/services-sqs-configure.html).
