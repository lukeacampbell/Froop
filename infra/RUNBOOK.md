# Froop dev runbook: the steps outside Terraform (OPS-T10)

This is the **how**. The live **where we are** is
[`planning/architecture/build-and-operation/aws-deploy-tracker.md`](../planning/architecture/build-and-operation/aws-deploy-tracker.md);
update its rows (status, evidence, date) as you finish a step. Each step below names its tracker ID.

Rules for this file: placeholders are in `<angle brackets>`; never paste a real account ID, email address, ARN of a secret, key, or token into the repository, a PR, or a log. Everything runs in `us-east-1`: check `aws configure get region`, or pass `--region us-east-1` to every command. There is one environment, `dev` (OPS-013). Deploys go through CI only, except step 1 (OPS-T11 criterion 4).

Who does what: the **account holder** (Ryan Fusco) does steps 0 to 5 and 9 to 13. The **repository owner** (Luke Campbell) does step 6 (GitHub settings). Anyone can read the tracker.

## Order at a glance

| # | Step | Tracker | When |
|---|---|---|---|
| 0 | Tools and sign-in | | once |
| 1 | Bootstrap (state bucket, CI roles, ECR) | AWS-26 | once, before anything else |
| 2 | Bedrock model access | AWS-05 to AWS-07 | before the first deploy |
| 3 | SES sender and recipients | AWS-08 | before the first deploy |
| 4 | CloudFront signing key: make it, commit the public half | AWS-09 | before the first deploy |
| 5 | Credits and free-tier check | AWS-04 | once |
| 6 | GitHub environment and variables | AWS-13 to AWS-15 | before the first deploy |
| 7 | Deploy through CI | AWS-27 to AWS-35 | every push to `main` |
| 8 | Store the private signing key, delete the local copy | AWS-10 | after the first deploy |
| 9 | Seed the Jobicy catalog | AWS-34 | after the first deploy |
| 10 | Turn on schedules | AWS-36 | after the smoke test |
| 11 | Redrive a dead-letter queue | AWS-43 | when an alarm fires |
| 12 | Delete a student's data by hand | | on request |
| 13 | Teardown | AWS-50 | after the course (OPS-T12) |

## 0. Tools and sign-in

From a fresh clone:

```sh
git clone https://github.com/lukeacampbell/Froop.git && cd Froop
git config core.hooksPath .githooks
python -m venv .venv && . .venv/bin/activate        # Windows: .venv\Scripts\Activate.ps1
pip install -r requirements-dev.txt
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

The first deploys apply in stages as inputs appear: `data` and `ops` always; `app` once the API image and `signing_public_key.pem` exist; `ingestion` once the scraper image is set; `resumes` once its three images and `render_queue` are set. Read the plan in the job log before approving `terraform`. `discovery.yml`, if still present, is the interim Jobicy deploy and shares the same state and lock: use one path at a time (AWS-49). Nobody runs `terraform apply` for dev from a laptop.

If a deploy fails after the first approval, fix the cause and push again; applies and image tags are safe to repeat. If Terraform reports a held state lock, wait for the other run; only if no run is active, `terraform force-unlock` with the lock ID, as the account holder.

## 8. CloudFront signing key, second half (OPS-014, AWS-10)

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

Alarms (SNS email) fire on a dead-letter queue backlog. Dead-letter queues: `froop-dev-discovery-dlq`, `froop-dev-parser-dlq`, `froop-dev-render-dlq`.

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

1. **Find the `sub`:** Cognito, the user pool, Users, the user's `sub`. (CLI: `aws cognito-idp list-users --user-pool-id <pool ID> --filter 'email = "<address>"' --region us-east-1`.)
2. **DynamoDB items.** Table `froop-dev`; the student's partition is `PK = USER#<sub>` (profile, settings, bank documents and items, subscriptions, matches). Query it, then delete each item by `PK` and `SK`:

```sh
aws dynamodb query --table-name froop-dev --region us-east-1 \
  --key-condition-expression 'PK = :p' --expression-attribute-values '{":p":{"S":"USER#<sub>"}}' \
  --projection-expression 'PK, SK' --output json > keys.json     # keep keys.json out of git
aws dynamodb delete-item --table-name froop-dev --region us-east-1 \
  --key '{"PK":{"S":"USER#<sub>"},"SK":{"S":"<SK from keys.json>"}}'
```

   Page through results if `LastEvaluatedKey` is returned, and query again until the count is zero. Private sources are removed for Jobicy (WEB-015), but check for any `SOURCE#` item the student created. Shared postings are not the student's and stay.
3. **S3 objects.** Everything under the student's prefix in the uploads and resumes buckets:

```sh
aws s3 rm "s3://froop-dev-<account ID>-uploads/uploads/<sub>/" --recursive --region us-east-1
aws s3 rm "s3://froop-dev-<account ID>-resumes/resume/<sub>/" --recursive --region us-east-1
aws s3 ls "s3://froop-dev-<account ID>-uploads/uploads/<sub>/" --region us-east-1   # empty
```

   Check the key layout with `aws s3 ls` first (the prefix is `uploads/` and `resume/` plus the `sub`, WEB-012). The buckets are versioned: also delete old versions and delete markers (`aws s3api list-object-versions --prefix <prefix>`, then `delete-objects`), or they remain.
4. **Cognito user last:** `aws cognito-idp admin-delete-user --user-pool-id <pool ID> --username <sub> --region us-east-1`. Deleting the Cognito user alone doesn't delete the data.
5. Delete `keys.json`. Record in the tracker only that a deletion was done and the date.

## 13. Teardown (OPS-T12, AWS-50)

After the course, on the teardown date set in OPS-T12 (recommended: one week after grades are posted), follow OPS-T12's ordered list in [`implementation-plan.md`](../planning/architecture/build-and-operation/implementation-plan.md): `terraform destroy` for dev, then delete the ECR images and repositories, the state bucket, the signing-key secret, and the SES identities, then remove teammates' IAM users and group and the GitHub OIDC roles. This runbook doesn't repeat that list, so it can't drift from it.
