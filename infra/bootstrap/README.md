# Bootstrap (OPS-T02) and account setup (OPS-T11)

Run once, by hand, by the account owner (Ryan Fusco). It's the only Terraform ever
applied from a laptop (OPS-T11 criterion 4); everything else deploys through CI.

**Creates:** the Terraform state bucket `froop-tfstate-<account>` (versioned, encrypted, private, with native lockfile locking), the CI roles `froop-github-deploy` (main, through the `froop-dev` environment), `froop-github-plan` (pull requests, read-only) and `froop-github-smoke` (OPS-T15's `smoke.yml`, through the `froop-dev` environment; read-only plus a throwaway student on dev), the `froop-boundary` permissions boundary, and seven ECR repositories `froop-{api,scraper,renderer,parser,matcher,notifier,dispatcher}`, each keeping its last 10 images.

**Reads, doesn't create:** the account's existing GitHub OIDC provider for `token.actions.githubusercontent.com` (an account can hold only one per URL).

**Costs:** the state bucket and ECR storage are a few cents a month. Nothing else here is billed.

## Before you start (OPS-T11)

1. Confirm the account's OIDC provider exists: IAM, then Identity providers, `token.actions.githubusercontent.com`. If it doesn't, set `create_github_oidc_provider = true`.
2. Use an admin profile for this account: `aws sts get-caller-identity` shows the account ID you expect.
3. Check the quotas (criterion 7), in Service Quotas for us-east-1:
   - Lambda, Concurrent executions: at least 50 (a new account may have 10, which breaks reserved concurrency and SQS scaling).
   - Bedrock: tokens per minute for the chosen Haiku model.
4. Turn on Bedrock model access in us-east-1 for the parser's small Claude Haiku model and the Matcher's model (criterion 8). Anthropic models may need a one-time use-case form. Record the model IDs and their prices per 1,000 input and output tokens for JDM-T05 (EB-Q14).
5. Check the credits and free-tier terms, including whether they cover Bedrock, and write the result in the OPS-T10 runbook (criterion 2).

## First run (two steps)

The state bucket can't hold the state of the run that creates it, so the first apply keeps state locally, then moves it into the bucket.

```sh
cd infra/bootstrap
terraform init
terraform plan  -var aws_account_id=<account ID>      # read it before applying
terraform apply -var aws_account_id=<account ID>

cp backend.tf.example backend.tf
terraform init -migrate-state -backend-config="bucket=froop-tfstate-<account ID>"
rm terraform.tfstate terraform.tfstate.backup           # now in the bucket
```

Then:

- **Criterion 4, idempotent:** `terraform plan -var aws_account_id=<account ID>` reports no changes.
- **Criterion 5, locking:** once `infra/envs/dev` is initialized against the bucket, `sh infra/bootstrap/check_lock.sh infra/envs/dev` starts two plans at once and passes only if one fails on the state lock.

## Hand the outputs to CI (OPS-T11 criterion 5)

`terraform output` gives the values. In GitHub, create the environment `froop-dev` with a deployment-branch rule of **main only** and an account-owner reviewer, then set these variables (identifiers, not secrets) as **repository** variables. `ci.yml`'s pull-request plan job runs in no environment (the plan role trusts pull requests, not an environment), so it can't read an environment's variables; the deploy jobs run in `froop-dev` and read the repository's too. Each deploy job (`images`, `terraform`, `dashboard`) waits for the environment's reviewer, so one deploy asks for three approvals.

| Variable | Value |
|---|---|
| `AWS_ACCOUNT_ID` | the account ID |
| `AWS_REGION` | `us-east-1` |
| `AWS_DEPLOY_ROLE_ARN` | `deploy_role_arn` |
| `AWS_SMOKE_ROLE_ARN` | `smoke_role_arn` (`smoke.yml`, OPS-T15). Also set `SMOKE_EMAIL`, a verified SES sandbox address, as a `froop-dev` **environment** variable, and optionally `SMOKE_AFTER_DEPLOY=true` to run the smoke after each successful Deploy |
| `AWS_PLAN_ROLE_ARN` | `plan_role_arn` (`ci.yml`'s read-only plan on pull requests; the plan is skipped, with a notice, until this and the variables above are set) |
| `TF_VARS_JSON` | optional: dev's other settings as one line of JSON, written to `infra/envs/dev/ci.auto.tfvars.json` (the sender address, alarm emails, callback URLs, and so on; see `terraform.tfvars.example`) |
| `TF_STATE_BUCKET` | `state_bucket` |
| `FROOP_PERMISSIONS_BOUNDARY_ARN` | `permissions_boundary_arn` |
| `SCRAPER_ECR_REPOSITORY_URL` | `ecr_repository_urls["scraper"]` (likewise for the other images, OPS-T05) |

A private repository on a free GitHub plan can't use environment reviewers or branch rules; Luke Campbell, as the repository owner, can turn them on with GitHub Pro from the Student Developer Pack.

## What the roles can do

- **Deploy role:** manages only `froop-*` resources (Lambda, SQS, DynamoDB tables, buckets, log groups, alarms, SNS, Scheduler, secret metadata, the budget) plus Cognito, API Gateway, and CloudFront, whose IDs are random. It creates and changes roles only named `froop-*` and only with `froop-boundary` attached, passes them only to Lambda and Scheduler, and can never touch its own role, the plan role, or the boundary. It can't read table items, the signing key, or objects outside the state and static-site buckets.
- **Plan role:** AWS `ReadOnlyAccess`, the state bucket, and the state lock, but denied table items, objects outside the state bucket, the signing key, queue messages, log events, and Cognito users.
- **`froop-boundary`:** the most any Froop Lambda or Scheduler role can do: logs, table items, objects, queues, invoking Lambda, sending email, invoking Bedrock, reading the secret, and putting metrics. It denies all of IAM. Each role's own policy narrows it to named resources.
