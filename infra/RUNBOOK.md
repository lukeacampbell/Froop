# Froop dev runbook: the steps outside Terraform (OPS-T10)

This is the **how**. The live **where we are** is
[`planning/architecture/build-and-operation/aws-deploy-tracker.md`](../planning/architecture/build-and-operation/aws-deploy-tracker.md);
update its rows (status, evidence, date) as you finish a step. Each step below names its tracker ID.

Rules for this file: placeholders are in `<angle brackets>`; never paste a real account ID, email address, ARN of a secret, key, or token into the repository, a PR, or a log. Everything runs in `us-east-1`: check `aws configure get region`, or pass `--region us-east-1` to every command. There is one environment, `dev` (OPS-013). Deploys go through CI only, except step 1 (OPS-T11 criterion 4).

**Already done on dev (2026-12-07).** The tracker has these as Done: AWS-09 (public key committed, PR #77), AWS-10 (private key stored, local copy deleted), AWS-29 (`data` and `ops` applied), AWS-31 (`app` applied) and AWS-34 (catalog seeded). Steps 4, 8 and 9 and the `data`, `ops` and `app` stages of step 7 below are first-time steps for a **new account**: on dev, do not repeat them (repeating step 4 or 8 would replace the signing key). Check the tracker before repeating anything.

Who does what: the **account holder** (Ryan Fusco) does steps 0 to 5 and 9 to 13. The **repository owner** (Luke Campbell) does step 6 (GitHub settings). Anyone can read the tracker.

## Order at a glance

| # | Step | Tracker | When |
|---|---|---|---|
| 0 | Tools and sign-in | | once |
| 1 | Bootstrap (state bucket, CI roles, ECR) | AWS-26 | once, before anything else |
| 2 | Bedrock model access | AWS-05 to AWS-07 | before the first deploy |
| 3 | SES sender and recipients | AWS-08 | before the first deploy |
| 4 | CloudFront signing key: make it, commit the public half | AWS-09 | new account only (done on dev) |
| 5 | Credits and free-tier check | AWS-04 | once |
| 6 | GitHub environment and variables | AWS-13 to AWS-15 | before the first deploy |
| 7 | Deploy through CI | AWS-27 to AWS-35 | every push to `main` |
| 8 | Store the private signing key, delete the local copy | AWS-10 | new account only (done on dev) |
| 9 | Seed the Jobicy catalog | AWS-34 | new account only (done on dev) |
| 10 | Turn on schedules | AWS-36 | after the smoke test |
| 11 | Redrive a dead-letter queue | AWS-43 | when an alarm fires |
| 12 | Delete a student's data by hand | | on request |
| 13 | Teardown | AWS-50 | after the course (OPS-T12) |
| 14 | Matcher: lexical fallback when Bedrock quota is unavailable | AWS-40 (JDM-017, JDM-T14) | when Bedrock has no quota |
| 15 | Matcher: seed, refresh, investigate a failure, redrive, limits | AWS-39, AWS-40 (JDM-T10 criterion 4) | smoke test, and whenever matches stop appearing |

## 0. Tools and sign-in

From a fresh clone:

```sh
git clone https://github.com/lukeacampbell/Froop.git && cd Froop
git config core.hooksPath .githooks
python -m venv .venv && . .venv/bin/activate        # Windows: .venv\Scripts\Activate.ps1
pip install -r requirements-dev.txt
for d in services/* libs/*; do                       # each folder's own requirements, as CI installs them
  if [ -f "$d/requirements-dev.txt" ]; then pip install -r "$d/requirements-dev.txt"
  elif [ -f "$d/requirements.txt" ]; then pip install -r "$d/requirements.txt"; fi
done
python scripts/run_tests.py                          # optional: every folder's tests, no AWS needed
```

You need AWS CLI 2.32 or later, Terraform 1.14 or later, `openssl`, and `gh`. Sign in as the **admin profile of the account holder** for steps 1 to 5 and 8 to 13. Teammates sign in with `aws login` (IAM users `graham-cohick`, `luke-campbell`, group `froop-developers`: read-only plus invoking `froop-*` Lambdas, redriving `froop-*` queues, and querying logs, OPS-T11).

```sh
aws sts get-caller-identity --region us-east-1     # the account ID must be the one you expect
aws configure get region                            # must print us-east-1
```

## 1. Bootstrap (OPS-T02, AWS-26)

Creates the state bucket `froop-tfstate-<account ID>`, the roles `froop-github-deploy` and `froop-github-plan`, the `froop-boundary` permissions boundary, and the seven ECR repositories. The account's GitHub OIDC provider must already exist (IAM, Identity providers, `token.actions.githubusercontent.com`); if it doesn't, add `-var create_github_oidc_provider=true`. Full detail and the role limits: [`infra/bootstrap/README.md`](bootstrap/README.md).

```sh
cd infra/bootstrap
terraform init
terraform plan  -var aws_account_id=<account ID>      # read it before applying
terraform apply -var aws_account_id=<account ID>

cp backend.tf.example backend.tf
terraform init -migrate-state -backend-config="bucket=froop-tfstate-<account ID>"
rm terraform.tfstate terraform.tfstate.backup           # now in the bucket
terraform plan -var aws_account_id=<account ID>         # must report no changes
terraform output                                        # keep this open for step 6
```

**The OIDC subject (fixed 2026-12-07, PR #78).** This repository has GitHub's *immutable* subject claims turned on, so the token's `sub` is `repo:<owner>@<owner id>/<repo>@<repo id>:environment:froop-dev` (or `:pull_request`), not `repo:lukeacampbell/Froop:...`. Both roles trust both forms, from `github_repository` and `github_repository_immutable` (a default in `infra/bootstrap/variables.tf`). If CI fails with `Not authorized to perform sts:AssumeRoleWithWebIdentity`:

1. In the failing job's log, or by decoding the token's `sub` claim, read the subject GitHub actually sent.
2. If the repository was transferred, renamed, or recreated, its IDs changed: update `github_repository_immutable` (find the IDs with `gh api repos/lukeacampbell/Froop --jq '.id, .owner.id'`), then re-run `terraform apply -var aws_account_id=<account ID>` here. This is a laptop apply, allowed only for bootstrap.
3. Trust is limited to the `froop-dev` environment (deploy) and pull requests (plan); never widen it to a wildcard.

## 2. Bedrock model access (OPS-006, AWS-05 to AWS-07)

Both the parser (EB-024) and the Matcher use **Amazon Nova Micro**, inference profile `us.amazon.nova-micro-v1:0`, in `us-east-1`. Amazon models need no use-case form.

```sh
aws bedrock list-foundation-models --by-provider amazon --region us-east-1 \
  --query "modelSummaries[?contains(modelId,'nova-micro')].modelId"
aws bedrock get-foundation-model-availability --model-id amazon.nova-micro-v1:0 --region us-east-1
```

It should report authorized, with the entitlement available. If the console asks, open Bedrock, Model access, in us-east-1, and enable Nova Micro.

**Price** (AWS Price List API, verified 2026-12-06): $0.000035 per 1,000 input tokens and $0.00014 per 1,000 output tokens, which is 35 and 140 micro-USD. Re-verify before changing it: the Price List API is served from `us-east-1` (`aws pricing get-products --service-code AmazonBedrock --region us-east-1 --filters Type=TERM_MATCH,Field=regionCode,Value=us-east-1`, then find Nova Micro's input and output token usage types). Put the prices in `TF_VARS_JSON` (step 6) as `bedrock_pricing`, with `bedrock_pricing_version` set to `aws-price-list-<date>` and `bedrock_model_matcher` set to the model ID. The reservation package (JDM-I04) uses these numbers to hold spend under the `cost_cap_*` variables, so a wrong price means a wrong cap. Never hard-code them elsewhere (OPS-002).

## 3. SES sender and recipients (OPS-008, AWS-08)

The account stays in the **SES sandbox** (OPS-008). Consequences you must expect:

- Mail goes only to **verified** addresses, at most 200 a day and 1 a second. A student whose address isn't verified gets nothing; the Notifier records a failed send.
- The sender must be verified too. A free-mail sender may land in spam; check it.
- Production access is a separate request, deferred.

Verify the one sender (`ses_sender_address`), and each team and demo recipient. Each address gets a message with a link; open it.

```sh
aws sesv2 create-email-identity --email-identity <address> --region us-east-1
aws sesv2 list-email-identities --region us-east-1                          # VerificationStatus SUCCESS
aws sesv2 get-email-identity --email-identity <address> --region us-east-1 --query VerificationStatus
aws sesv2 get-account --region us-east-1 --query ProductionAccessEnabled    # false = sandbox
```

Set the sender in `TF_VARS_JSON` (step 6) as `ses_sender_address`. Add a demo recipient the same way, before the demo.

## 4. CloudFront signing key, first half (OPS-014, AWS-09)

**Done on dev** (AWS-09, 2026-12-06; the public half is on `main`). Read this step only for a new account. Do not regenerate the key on dev: it would invalidate the stored private half.

Terraform never makes this key (its private half would land in state). Make it by hand, **outside the repository**, then commit only the public half.

```sh
umask 077
mkdir -p "$HOME/froop-signing-key" && cd "$HOME/froop-signing-key"     # NOT inside the clone
openssl genrsa -out private_key.pem 2048
openssl rsa -pubout -in private_key.pem -out public_key.pem
cp public_key.pem <path to clone>/infra/envs/dev/signing_public_key.pem
cd <path to clone> && git add infra/envs/dev/signing_public_key.pem
```

Commit the public half on a branch and open a PR. Check `git diff --cached` shows `BEGIN PUBLIC KEY` and never `PRIVATE KEY`. Keep `private_key.pem` until step 8, then delete it. Without the public key file, Terraform does not plan the `app` module.

## 5. Credits and free-tier check (OPS-T11 criterion 2, AWS-04)

In the Billing console, Credits, note which credits exist, their expiry, and whether they cover Bedrock, SES, and CloudFront. Write one line of the result in the tracker row AWS-04 (no account ID). Also confirm Cost Explorer and the billing alert are on (AWS-01).

## 6. GitHub environment and variables (OPS-T11 criterion 5, AWS-13 to AWS-15)

Done by the repository owner, from the account holder's `terraform output` of step 1. Everything below is an identifier or a setting, never a secret. No AWS key belongs in GitHub.

1. Settings, Environments, create **`froop-dev`**: deployment branches **main only**, one required reviewer (the account holder). A private repository on a free plan can't do this without GitHub Pro (Student Developer Pack).
2. Settings, Secrets and variables, Actions, **Variables** tab, as **repository** variables (the pull-request plan job runs in no environment, so environment-only variables would be invisible to it):

| Variable | Value |
|---|---|
| `AWS_ACCOUNT_ID` | the account ID |
| `AWS_REGION` | `us-east-1` |
| `AWS_DEPLOY_ROLE_ARN` | `terraform output deploy_role_arn` |
| `AWS_PLAN_ROLE_ARN` | `terraform output plan_role_arn` (until it is set, `ci.yml`'s plan job skips with a notice) |
| `TF_STATE_BUCKET` | `terraform output state_bucket` |
| `FROOP_PERMISSIONS_BOUNDARY_ARN` | `terraform output permissions_boundary_arn` |
| `FROOP_TABLE_NAME` | `froop-dev` (read by `discovery.yml` as `TF_VAR_table_name`; `deploy.yml` doesn't need it) |
| `SCRAPER_ECR_REPOSITORY_URL` | `terraform output -json ecr_repository_urls` and take `scraper` |
| `TF_VARS_JSON` | one line of JSON, below |

`TF_VARS_JSON` is written to `infra/envs/dev/ci.auto.tfvars.json` by `deploy.yml`, so a setting never needs a code change. Names must match `infra/envs/dev/variables.tf` (see `terraform.tfvars.example`):

```json
{"ses_sender_address":"<verified sender>","bedrock_model_matcher":"us.amazon.nova-micro-v1:0","bedrock_pricing_version":"aws-price-list-<date>","bedrock_pricing":{ "...": "see variables.tf for the shape" },"alarm_email_addresses":["<team address>"],"render_queue":{"arn":"<render queue ARN>","dead_letter_queue_name":"froop-dev-render-dlq","visibility_timeout_seconds":960}}
```

Add `render_queue` only once the ingestion module outputs it (OPS-Q14, AWS-20); `resumes` isn't planned without it. After the first deploy with the app module, also set `callback_urls`, `sign_out_urls`, and `dashboard_origins` to the CloudFront address (`terraform.tfvars.example` shows the form). Confirm each `alarm_email_addresses` address in the SNS subscription email (AWS-11).

3. Branch protection on `main`: `ci.yml` required, no force push or deletion, squash-only merges (AWS-16).

## 7. Deploy through CI (`deploy.yml`, OPS-T06, AWS-27 to AWS-35)

Every push to `main` runs `.github/workflows/deploy.yml`. One deploy runs at a time (`concurrency: froop-dev-deploy`). Each job after `checks` is in the `froop-dev` environment, so **each waits for the reviewer's approval**: one deploy asks for three approvals. Approve in the run's page in GitHub Actions.

| Job | What it does |
|---|---|
| `checks` | Calls `ci.yml`: lint, every folder's unit tests, Terraform checks, image builds, Renderer TeX tests. |
| `images` | Assumes the deploy role through OIDC. Builds and pushes only the changed images (and any repository still empty), tagged with the commit SHA (`scripts/ci_images.py`, `scripts/build_images.py`). |
| `terraform` | Writes `TF_VARS_JSON`, plans `infra/envs/dev` against the state bucket, runs `scripts/check_plan.py` (the apply stops if the plan deletes or replaces anything), then applies. Hands the outputs on. |
| `dashboard` | Runs only when the static-site bucket and distribution exist. Builds `web/` with dev's API URL and Cognito settings, syncs it to the static-site bucket, and invalidates CloudFront. |

The first deploys apply in stages as inputs appear (on dev, `data`, `ops`, `app` and `ingestion` are already applied: AWS-29, AWS-31, AWS-32): `data` and `ops` always; `app` once the API image and `signing_public_key.pem` exist; `ingestion` once the scraper image is set; `resumes` once its three images and `render_queue` are set. Read the plan in the job log before approving `terraform`. `discovery.yml`, if still present, is the interim Jobicy deploy and shares the same state and lock: use one path at a time (AWS-49). Nobody runs `terraform apply` for dev from a laptop.

**Check the deploy worked (OPS-T14, OPS-T15).** Start the `smoke.yml` workflow by hand (`gh workflow run smoke.yml`, then approve it for `froop-dev`), or run the same flow from your clone as the account holder: `python scripts/smoke_dev.py` (needs the admin profile; to also drive the dashboard in Chromium, `pip install playwright==1.65.3 && playwright install chromium` and set `SMOKE_BROWSER=1`; leave it unset otherwise, since any value turns it on). It signs in a throwaway student, uploads a synthetic resume, gets a rendered match and signed PDF, redrives a DLQ, deletes everything it made, and prints one PASS or FAIL line per step. `run passed` means dev works.

If a deploy fails after the first approval, fix the cause and push again; applies and image tags are safe to repeat. If Terraform reports a held state lock, wait for the other run; only if no run is active, `terraform force-unlock` with the lock ID, as the account holder.

## 8. CloudFront signing key, second half (OPS-014, AWS-10)

**Done on dev** (AWS-10, 2026-12-07: stored, checked against the public key, local copy deleted). Read this step only for a new account or a rotation.

Only after the first deploy has created the empty secret `froop-dev-cloudfront-signing-key` (the `data` module). The API and the Notifier read it when signing a link, so until it is set, resume links fail visibly (an error on the dashboard, or `notifyStatus: failed` on a digest match).

```sh
aws secretsmanager put-secret-value --region us-east-1 \
  --secret-id froop-dev-cloudfront-signing-key \
  --secret-string file://"$HOME/froop-signing-key/private_key.pem"
aws secretsmanager describe-secret --secret-id froop-dev-cloudfront-signing-key --region us-east-1 \
  --query 'VersionIdsToStages'          # one version, AWSCURRENT: do not call get-secret-value
shred -u "$HOME/froop-signing-key/private_key.pem" 2>/dev/null || rm -P "$HOME/froop-signing-key/private_key.pem" 2>/dev/null || rm "$HOME/froop-signing-key/private_key.pem"
rm -r "$HOME/froop-signing-key"
```

Use the account holder's admin profile: the deploy and plan roles can't read or write the value, by design. The secret is readable only by the API and Notifier roles. No rotation in v1; to rotate, repeat steps 4 and 8 and replace the committed public key.

## 9. Seed the Jobicy catalog (AWS-34)

**Done on dev** (AWS-34, 2026-12-07: one discovery pass seeded the catalog `META` item and checkpoint, 264 postings stored as the quiet baseline). Repeat only for a new account.

There is no separate seed script for Jobicy. The scraper conditionally writes the `SOURCE#jobicy.engineering` / `META` item the first time it runs, without overwriting anything (JDM-T03), so seeding is the first discovery run. Keep `schedule_enabled` false for it. Account holder or a teammate with the developer role, after `ingestion` is deployed (queue `froop-dev-discovery`, console or CLI):

```sh
aws sqs send-message --region us-east-1 \
  --queue-url "$(aws sqs get-queue-url --queue-name froop-dev-discovery --region us-east-1 --query QueueUrl --output text)" \
  --message-body '{"schemaVersion": 1, "sourceId": "jobicy.engineering"}'
aws logs tail /aws/lambda/froop-dev-scraper --since 15m --region us-east-1
```

The log should end with `baselineComplete=true`. A second message within the same UTC hour returns `busy_or_cooldown`. Details: [`infra/README.md`](README.md). If JDM-T03 later adds a catalog seed script, put its command here and in the tracker.

## 10. Turn on schedules (AWS-36)

Both default to false. Turn them on only after the smoke test in the tracker (section 5) passes through the Renderer and the sandbox email, because digests send real email to verified recipients and discovery costs Bedrock tokens.

1. Set in `TF_VARS_JSON`: `"schedule_enabled": true` (hourly discovery, minute 17 UTC) and, later, `"digest_schedules_enabled": true` (digest emails).
2. Update the repository variable, then push any commit to `main` or re-run `deploy.yml`, and approve the three jobs.
3. To stop: set the value back to `false` and deploy. This doesn't cancel queued messages; for an immediate pause also disable the Lambda event-source mapping in the console, and reconcile it in Terraform afterward.

## 11. Redrive a dead-letter queue (AWS-43)

Alarms (SNS email) fire on a dead-letter queue backlog. Dead-letter queues: `froop-dev-discovery-dlq`, `froop-dev-parser-dlq`, `froop-dev-render-dlq`, `froop-dev-match-dlq`. The Matcher's own queues have extra rules: see step 15 before redriving `froop-dev-match-dlq`.

1. Find the cause first. Inspect the Lambda's logs (`aws logs tail /aws/lambda/<function> --since 1h --region us-east-1`; logs hold statuses and IDs, never resume text) and the message attributes. A redrive without a fix just fails again.
2. Fix the cause (deploy a fix, or restore a permission or quota).
3. Redrive: SQS console, the DLQ, **Start DLQ redrive**, back to the source queue (or CLI):

```sh
aws sqs start-message-move-task --region us-east-1 \
  --source-arn arn:aws:sqs:us-east-1:<account ID>:froop-dev-discovery-dlq
aws sqs list-message-move-tasks --region us-east-1 \
  --source-arn arn:aws:sqs:us-east-1:<account ID>:froop-dev-discovery-dlq
```

Handlers are idempotent (conditional writes), so a second delivery is safe. Don't delete checkpoint or posting items as a retry strategy.

## 12. Delete a student's data by hand (WEB-012, SYS-Q05)

There is no account deletion in the app. On request, the account holder deletes everything for one student, identified by their Cognito `sub`. Confirm the request comes from the student. Don't write the student's email or `sub` anywhere but your own terminal.

The order matters. A signed-in student, a token already issued, or work already in a queue can still write after you start, so a count taken early can be stale by the time the user is deleted. Stop the writers first, wait out the last one, verify, and only then delete the Cognito user.

Set these once in your terminal (no file):

```sh
POOL=<pool ID>; SUB=<sub>; ACCT=<account ID>
UP="froop-dev-$ACCT-uploads"; RS="froop-dev-$ACCT-resumes"
```

1. **Find the `sub`:** Cognito, the user pool, Users, the user's `sub`. (CLI: `aws cognito-idp list-users --user-pool-id "$POOL" --filter 'email = "<address>"' --region us-east-1`.)
2. **Stop the student writing:** `aws cognito-idp admin-disable-user --user-pool-id "$POOL" --username "$SUB" --region us-east-1`, then `aws cognito-idp admin-user-global-sign-out --user-pool-id "$POOL" --username "$SUB" --region us-east-1`. This blocks new sign-ins and refresh tokens. It does **not** cancel an access token already issued: that token works until it expires (about an hour). Note the time; the last possible API write is one hour after it.
3. **Wait out the last writers.** Note the time you finished step 2 as T. Don't verify before the deadline below. Nothing here is a queue you can count for uploads, so the proof is a time bound plus quiet metrics.
   - **API writes:** an access token issued before step 2 works until it expires, about an hour (T + 60 min).
   - **Presigned uploads:** a presigned POST issued just before step 2 stays valid for 15 minutes (`UPLOAD_LINK_SECONDS`, EB-018) after it was issued, so the last possible upload lands by T + 75 min.
   - **Parser (no queue):** `froop-dev-parser` is **not** behind an SQS queue. The uploads bucket invokes the Lambda asynchronously (`infra/modules/resumes/parser.tf`). An async event is retried once and kept for at most 3,600 seconds (`maximum_event_age_in_seconds`), then goes to `froop-dev-parser-dlq`; a run lasts at most the parser timeout (120 seconds). So the last possible parser write is the last upload plus 3,600 + 120 seconds: **T + 75 min + 62 min, about T + 2 h 20 min.** An empty DLQ alone does not prove the parser is idle, so also check the metrics below.
   - **Renderer:** renders on `froop-dev-render` are SQS. Check `aws sqs get-queue-attributes --queue-url <queue URL> --attribute-names ApproximateNumberOfMessages ApproximateNumberOfMessagesNotVisible --region us-east-1` is 0 and 0 (a message not visible is being processed; `render_queue.visibility_timeout_seconds` in step 6 is the upper bound).
   - **Dead-letter queues** `froop-dev-parser-dlq` and `froop-dev-render-dlq` are empty (the same command), or a redrive could write later.

   After the deadline (T + 2 h 20 min), confirm the parser is idle: in CloudWatch, for the function `froop-dev-parser` over the last 15 minutes, `Invocations` is 0 and `ConcurrentExecutions` (Maximum) is 0, and `AsyncEventAge` shows no new data points. Also list the student's upload prefix twice, 5 minutes apart, and confirm no object has a newer `LastModified`: `aws s3api list-objects-v2 --bucket "$UP" --prefix "uploads/$SUB/" --query 'Contents && max_by(Contents,&LastModified).LastModified' --region us-east-1`. A student with no current uploads makes `Contents` missing, so the guarded query prints `null` (or nothing) instead of failing; that is a valid empty listing. Treat two successful empty listings 5 minutes apart as a pass, the same as two identical timestamps. This still matters on a versioned bucket, because a delete marker can hide older versions, so step 6 still checks every object version. If any check fails, wait and repeat; don't continue. If the Lambda was busy for other students, `Invocations` may be above 0. A log search can't show that this student's invocation is finished, because a `START` line carries neither the student ID nor the S3 key. Don't use one. Wait until the quiet metrics above hold for a full 15-minute window.
4. **DynamoDB items.** Table `froop-dev`; the student's partition is `PK = USER#<sub>` (profile, settings, bank documents and items, subscriptions, matches, work, regeneration requests, digest sends, cost reservations and counter). The index entries are attributes on those items, so deleting the items removes them. Keep the keys file **outside the clone**, and delete it at the end:

```sh
umask 077; K="$HOME/froop-delete-keys.json"          # NOT inside the clone
aws dynamodb query --table-name froop-dev --region us-east-1 --consistent-read \
  --key-condition-expression 'PK = :p' --expression-attribute-values "{\":p\":{\"S\":\"USER#$SUB\"}}" \
  --projection-expression 'PK, SK' --output json > "$K"      # add --starting-token if the output has NextToken
python - "$K" <<'EOF' | while read -r KEY; do aws dynamodb delete-item --table-name froop-dev --region us-east-1 --key "$KEY"; done
import json, sys
for i in json.load(open(sys.argv[1]))["Items"]:
    print(json.dumps({"PK": i["PK"], "SK": i["SK"]}))
EOF
```

   Page through results if `NextToken` is returned (the CLI pages by default, so the file normally holds everything). Private sources are removed for Jobicy (WEB-015), but check for any `SOURCE#` item the student created. Shared postings are not the student's and stay.
5. **S3 objects and every version.** The buckets are versioned, so `rm` alone leaves old versions and delete markers behind. Check the layout first with `aws s3 ls`: the prefixes are `uploads/<sub>/` in the uploads bucket and `resume/<sub>/` in the resumes bucket (WEB-012).

```sh
aws s3 rm "s3://$UP/uploads/$SUB/" --recursive --region us-east-1
aws s3 rm "s3://$RS/resume/$SUB/" --recursive --region us-east-1
python - "$UP" "uploads/$SUB/" "$RS" "resume/$SUB/" <<'EOF'
import boto3, sys
s3 = boto3.client("s3", region_name="us-east-1")
args = sys.argv[1:]
for bucket, prefix in zip(args[::2], args[1::2]):
    batch = []
    def flush():
        # DeleteObjects accepts at most 1,000 keys per request; stop on any per-key error.
        if batch:
            resp = s3.delete_objects(Bucket=bucket, Delete={"Objects": batch, "Quiet": True})
            if resp.get("Errors"):
                sys.exit(f"delete-objects errors in {bucket}: {resp['Errors']}")
            batch.clear()
    for page in s3.get_paginator("list_object_versions").paginate(Bucket=bucket, Prefix=prefix):
        for v in page.get("Versions", []) + page.get("DeleteMarkers", []):
            batch.append({"Key": v["Key"], "VersionId": v["VersionId"]})
            if len(batch) == 1000:
                flush()
    flush()
EOF
```

   The script pages through `list-object-versions`, collects Versions plus DeleteMarkers, deletes them in batches of at most 1,000 (the `DeleteObjects` limit), and checks every `delete-objects` response for an `Errors` array, stopping on the first error. Fix the cause and rerun before moving on; step 6 then verifies the prefixes are empty.

6. **Verify after the last possible writer** (step 3's deadline and quiet checks), never before:

```sh
aws dynamodb query --table-name froop-dev --region us-east-1 --consistent-read --select COUNT \
  --key-condition-expression 'PK = :p' --expression-attribute-values "{\":p\":{\"S\":\"USER#$SUB\"}}"   # Count 0
for B in "$UP:uploads/$SUB/" "$RS:resume/$SUB/"; do
  aws s3api list-object-versions --bucket "${B%%:*}" --prefix "${B#*:}" --region us-east-1 \
    --query '[length(Versions||`[]`), length(DeleteMarkers||`[]`)]'     # [0, 0]
done
```

   If anything came back, repeat steps 4 and 5 and verify again, after confirming nothing can still write.
7. **Cognito user last:** `aws cognito-idp admin-delete-user --user-pool-id "$POOL" --username "$SUB" --region us-east-1`. The pool signs in by email, so the stored username is the `sub`. Deleting the Cognito user alone doesn't delete the data.
8. Delete the temporary files: `rm -f "$K" "$HOME/froop-delete-versions.json"`. Record in the tracker only that a deletion was done and the date.

**What this does not delete.** CloudWatch Logs keep lines that carry the `sub` until `log_retention_days` passes. Emails already sent (digests) stay in the student's inbox. WEB-012 promises neither; tell the student if they ask. Shared job postings and catalog items are not the student's and stay.

## 13. Teardown (OPS-T12, AWS-50)

**Teardown date:** one week after the course's final grades are posted, and no later than 2027-02-23, one week before the account's AWS free plan ends on 2027-03-02 (OPS-T12 criterion 1). The account holder does every step, in this order (OPS-T12 criterion 2):

1. **Stop the schedules.** In `TF_VARS_JSON`, set `"schedule_enabled": false` and `"digest_schedules_enabled": false`, and let a deploy apply it, so nothing runs during teardown.
2. **Destroy dev.** Empty the `uploads`, `resumes` and `static-site` buckets (every object version), then, as the account holder with the state bucket still present, run `terraform init` and `terraform destroy` in `infra/envs/dev` with the same variables as CI. This is the one laptop apply allowed for dev.
3. **Delete what destroy leaves:** every image and the 7 `froop-*` ECR repositories (`aws ecr delete-repository --force`); the signing-key secret if it is still in its recovery window (`aws secretsmanager delete-secret --force-delete-without-recovery`); and the SES identities (`aws sesv2 delete-email-identity`).
4. **Remove access:** the IAM users `graham-cohick` and `luke-campbell`, the `froop-developers` group and its policies, the roles `froop-github-deploy`, `froop-github-plan` and the smoke role, the `froop-boundary` policy, and the GitHub OIDC provider if nothing else uses it (`terraform destroy` in `infra/bootstrap` removes the roles, boundary and repositories it created).
5. **Delete the state bucket last:** empty every object version, then delete it.
6. **In GitHub:** delete the `froop-dev` environment and the repository variables (`TF_VARS_JSON`, the role ARNs, `AWS_ACCOUNT_ID` and the rest of `gh variable list`).
7. **One billing cycle later,** confirm the bill is $0 (criterion 3), and update tracker AWS-50.

## 14. Matcher: switch to lexical fallback when Bedrock quota is unavailable (JDM-017, JDM-T14)

When Bedrock quota is unavailable (`ThrottlingException` / 0 tokens per day on `us.amazon.nova-micro-v1:0`, AWS-40), switch the Matcher onto deterministic keyword ranking (`MATCHER_RANKER=lexical`, version `lexical_v1`) and stop the parser from reserving Bedrock budget on leftover sections (`PARSER_MAX_LEFTOVER_SECTIONS=0`, EB-020). Both come from Terraform variables via `TF_VARS_JSON` (step 6), with no code change.

1. **Switch on the fallback in `TF_VARS_JSON`:**
   - Set `"matcher_ranker": "lexical"` (sets `MATCHER_RANKER=lexical` on `froop-dev-matcher`; skips Bedrock calls, budget reservations, and size limits, and emits `LexicalRankings` and `rankerMode`).
   - Add the complete `"parser"` object from `infra/envs/dev/variables.tf` with `"max_leftover_sections": 0` (sets `PARSER_MAX_LEFTOVER_SECTIONS=0` on `froop-dev-parser`; Terraform requires every field of the object):
     `"parser":{"timeout_seconds":120,"memory_mb":512,"max_retry_attempts":1,"time_limit_seconds":10,"pending_timeout_seconds":600,"max_leftover_sections":0,"max_section_chars":6000,"max_output_tokens":1500,"bedrock_timeout_seconds":20,"request_overhead_tokens":1000}`
2. **Deploy and verify:** trigger `deploy.yml` (step 7) so Terraform updates the Lambda environment variables, then run the Matcher recovery ticks and downstream smoke test (AWS-39 to AWS-42). Wait for any queued `froop-dev-match` messages to drain or re-invoke recovery so matches are ranked with `lexical_v1`.
3. **Switch back once Bedrock quota is granted:** confirm a small Bedrock `converse` test succeeds, then remove both `"matcher_ranker"` and `"parser"` from `TF_VARS_JSON` (restoring the defaults `bedrock` and `PARSER_MAX_LEFTOVER_SECTIONS=3`) and run `deploy.yml`. Because `ranking_v1` differs from `lexical_v1`, any re-queued work re-ranks cleanly under Bedrock.

### Shared dev state (AWS-49)

Use `deploy.yml` for dev applies. Run `discovery.yml` with deployment disabled for discovery checks. If a recovery requires its manual deployment job, coordinate with the other deploy owner, wait for every dev deployment to finish and hold main merges until the manual job completes. Both workflows use the same Terraform state.

## 15. Matcher: seed, refresh, investigate, redrive (JDM-T10 criterion 4, AWS-39, AWS-40)

The Matcher (`froop-dev-matcher`, `services/matcher/`) has two jobs. A **recovery run** (`{"schemaVersion": 1, "task": "matcher_recovery"}`) scans bounded pages of the table, fans pending discoveries and new enrollments out as match references on `froop-dev-match`, and saves a cursor in a fenced checkpoint item. A **queue run** (SQS from `froop-dev-match`) ranks one posting for one student with Bedrock (or with keyword ranking while `MATCHER_RANKER=lexical`, step 14), writes the match, and hands a render payload to `froop-dev-render`. The hourly schedule `froop-dev-matcher-recovery-hourly` (`cron(47 * * * ? *)`) runs it when `schedule_enabled` is true (on in dev since 2026-12-08, AWS-36); while it is off, the recovery run is done by hand.

**Seed** (a new student's first matches; verified live on dev 2026-12-07). With schedules on, the hourly recovery run does this on its own within two hours. To do it at once, or with schedules off: a new subscription produces matches only after **two** manual invokes: tick 1 commits the enrollment work, tick 2 dispatches it to `froop-dev-match`. Wait for the first to return before the second.

```sh
for i in 1 2; do
  aws lambda invoke --function-name froop-dev-matcher --region us-east-1 --cli-binary-format raw-in-base64-out \
    --payload '{"schemaVersion": 1, "task": "matcher_recovery"}' /dev/stdout | head -c 300; echo; sleep 30
done                                   # {"status": "complete", "pages": N}
aws logs tail /aws/lambda/froop-dev-matcher --since 15m --region us-east-1     # on Git Bash, prefix with MSYS_NO_PATHCONV=1
```

Then watch `GET /matches` (or the queues below) for a few minutes. Postings with no existing Jobicy catalog need one discovery pass first (step 9).

**Refresh** (new postings). The scraper (`froop-dev-jobicy-hourly`, or the manual SQS message of step 9) stores new postings as pending discoveries; the next recovery run fans them out to subscribers. A student who is new to a source gets a backfill of recent postings at enrollment. **Backfilled matches are never sent by instant email (DEL-028):** they appear on the dashboard at once and wait for the next daily digest, even for an instant-mode student. Instant email is sent only for newly discovered postings, or by invoking the Notifier directly. To send a digest by hand, invoke `froop-dev-notifier` with `{"schemaVersion": 1, "mode": "daily", "scheduledTime": "<match's DIGEST#daily# date>T13:00:00Z"}`; a second invoke for the same window sends nothing more (one email per student per window, DEL-027).

**Investigate a failure.** Order matters, and the logs carry IDs and error types only (no posting or resume text):

1. Queues: `aws sqs get-queue-attributes --queue-url <url> --attribute-names ApproximateNumberOfMessages ApproximateNumberOfMessagesNotVisible --region us-east-1` for `froop-dev-match`, `froop-dev-match-dlq`, `froop-dev-render`, `froop-dev-render-dlq`. Messages "not visible" are in flight or waiting out the 720 second visibility timeout after a failed attempt; they retry up to 5 times, then go to the DLQ.
2. Matcher log: lines `matcher_record_failed` carry `errorType` and `awsErrorCode`; `FailedRecords` (namespace `Froop/Matcher`, dimension `FunctionName`) counts them. The usual causes, in the order to check:
   - `ThrottlingException` from Bedrock: the account's Nova Micro quota. Check `aws service-quotas list-service-quotas --service-code bedrock --region us-east-1 --query "Quotas[?contains(QuotaName,'Nova Micro')].[QuotaName,Value,Adjustable]"`. On 2026-12-07 dev read 0 requests and tokens per minute for on-demand and cross-region inference and nearly every record was throttled (AWS-40). Request an increase in Service Quotas (account holder), then let the queue retry. Until it arrives, switch to keyword ranking (step 14).
   - Parked or deferred work (and the `InvalidRankingOutput` metric for rejected model output): read the Work item's `state` and `errorCode` (partition `USER#<sub>`, key built by `froop_keys.work`). A cap deferral is `state` `deferred_budget` with `errorCode` `spend_cap`; a parked failure is `state` `failed` with an `errorCode` such as `ranking_input_too_large` or `invalid_ranking`. The `reason` field appears only in the `work_parked` log line, not on the stored item. Limits are the `MATCHER_MAX_*` variables, never code edits.
   - `TransactionCanceledException`: a conditional write lost a race (another worker holds the ranking lease, or the match already exists). It is safe and normally retries clean.
3. Spend: reserved micro-USD sits in three `CostCounter` windows, and any one of them can be the cap that stopped ranking. Check all three:
   - student hour: partition `USER#<sub>`, key `COST#HOUR#<hour>` (`froop_keys.user_cost_hour`), with the `CostReservation` items (`COSTRES#...`) beside it;
   - platform hour: partition `COST#HOUR#<hour>`, `SK` `META` (`froop_keys.platform_cost_hour`);
   - platform day: partition `COST#DAY#<date>`, `SK` `META` (`froop_keys.platform_cost_day`).
   Compare each with its `cost_cap_*` value.

**Fix the cause, then redrive (JDM-T10 runbook rules).**

- **Inspect first.** Read the failed record's Work item and the DLQ message (`aws sqs receive-message` on `froop-dev-match-dlq` with a short visibility timeout) before moving anything. A redrive without a fix fails again and spends reservations.
- **A live lease means a duplicate, not a failure.** The ranking lease (`MATCHER_LEASE_SECONDS`, 180) is shorter than the match queue visibility (720; Terraform checks it). A reference that finds a live lease retries, and after a worker crash the redelivered reference may be the only one left. Repeated duplicates can reach the DLQ. Inspect the Work item's lease and queue stamp (durable state) and the recovery checkpoint (fence) before redriving; wait for the lease to expire rather than clearing it.
- **Preserve IDs.** Redrive moves the original message back (`start-message-move-task`, step 11); never re-send by hand or rebuild a message, so the existing Work ID and request IDs are kept and the match is not created twice. A deliberate return of a Work item to pending clears its queue stamp: the next recovery run, or a retry, must claim it again.
- No-duplicate guarantee: the match write is conditional on the Work item and the match key, and the render handoff stores its payload before sending, so a replay changes nothing.

**Known limits.**

- **Scan scaling.** Recovery finds work by scanning the table in pages of `MATCHER_RECOVERY_PAGE_SIZE` (100), at most `MATCHER_RECOVERY_MAX_PAGES` (10) per run, resuming from the saved cursor. Cost and sweep time grow with table size; one full sweep takes many hourly runs once the table is large. Fine for a course demo; a secondary index would be needed beyond that (a Proposed follow-up, not built).
- **Conservative budget accounting.** Each Bedrock call reserves an **upper bound** before it is sent: the input size (from `CountTokens`, or the UTF-8 byte fallback plus `MATCHER_REQUEST_OVERHEAD_TOKENS`, capped at `MATCHER_MAX_INPUT_TOKENS`) plus the full `MATCHER_MAX_OUTPUT_TOKENS`, priced from the price table. That is not what Bedrock bills. The `BedrockSpendMicroUsd` metric (namespace `Froop/Bedrock`, dimension `Caller`, from #120, JDM-016) reports it once that revision is deployed; the `CostCounter` items above hold the same totals. Real spend is lower; a retried call reserves again. The caps and alarms are therefore on the safe side.
- **Email uncertainty.** If the Notifier crashes after SES accepts a message but before the match is marked `sent`, the match is marked failed (`stuck_sending`, after 15 minutes) and is not sent again. The student may have received it, or not. SES sandbox limits also apply (step 3).
- **Regeneration** (`POST /matches/{postingKey}/regenerate`) is accepted but nothing consumes it yet (JDM-T09 is Blocked).
