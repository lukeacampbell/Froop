# Operating Jobicy discovery and the Matcher in dev

The scraper seeds the shared DynamoDB table from the Jobicy engineering feed. The [AWS deploy tracker](../planning/architecture/build-and-operation/aws-deploy-tracker.md) records the completed dev baseline (AWS-34), schedule rollout (AWS-36), and remaining live discovery and match checks (AWS-39 and AWS-40).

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

## Seed or refresh the Jobicy feed

Dev deploys through [Deploy](../.github/workflows/deploy.yml) using the protected `froop-dev` environment. The [bootstrap instructions](bootstrap/README.md) cover account setup, GitHub variables, IAM roles and shared state.

1. In the dev account and region, open the SQS queue `froop-dev-discovery`. Check the source's `DISCOVERY` row for an active lease, baseline status and polling cooldown. An existing deployment keeps its checkpoint across refreshes.
2. When a pass is due, send one message to that queue.

   ```json
   {"schemaVersion":1,"sourceId":"jobicy.engineering"}
   ```

3. Follow `/aws/lambda/froop-dev-scraper` and the checkpoint until the traversal completes. On a fresh table the worker seeds source metadata and saves the initial postings quietly. A bounded invocation may enqueue a continuation. Verify `baselineComplete` and the source's `lastSuccessAt` before treating the seed as complete.
4. For a refresh, use the same queue and message after the next eligible poll time. Verify that `lastSuccessAt` advances. A newly discovered posting gets a pending row for Matcher fanout. Seeing existing postings again, or a pass with no new jobs, can legitimately produce zero pending rows. Preserve the checkpoint and pending rows on retries.
5. For student verification, use a subscribed student with saved settings and a parsed bank. Check the match for the posting and its render request. AWS-39 and AWS-40 track these live checks. Schedule activation is a separate AWS-36 rollout step.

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

To stop future ticks, set `schedule_enabled = false` in the dev Terraform configuration and deploy through the shared workflow. This does not cancel
queued work/continuations: disable the Lambda event-source mapping too if an
immediate pause is necessary, and reconcile any console change in Terraform.
Discovery shares `froop/dev/terraform.tfstate` with the rest of dev. Pausing discovery uses the schedule and event-source controls above.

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

### Recovery limits

- The recovery cursor bounds work per invocation, but a complete scan still reads across the table. Check checkpoint progress and DLQ depth before increasing the page budget. Enrollment starts from the first subscriber each sweep, so on a busy source later subscribers can wait across multiple ticks.
- Bedrock caps use a reservation based on the request's upper-bound estimate. A reservation can exceed the actual billed amount or survive a failed call. Reusing an attempt ID does not authorize a second invocation. Use billing data for actual charges.
- After an uncertain email send, inspect the delivery state and the dashboard. The Notifier claims the send before calling SES and suppresses another attempt even if the acknowledgement was lost. Preserve the original work, request and generation on redrive. A ready PDF remains accessible from the dashboard independently of the email outcome.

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
running; the workflow enforces it before deployment. See the deploy tracker for live verification.

References: [DynamoDB transaction limits](https://docs.aws.amazon.com/amazondynamodb/latest/developerguide/transaction-apis.html),
[SQS/Lambda retry configuration](https://docs.aws.amazon.com/lambda/latest/dg/services-sqs-configure.html).
