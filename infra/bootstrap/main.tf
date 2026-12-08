# OPS-T02: bootstrap, run once by hand by the account owner (OPS-T11 criterion 4).
# Creates the Terraform state bucket, the CI roles that trust the account's existing
# GitHub OIDC provider, the froop-boundary permissions boundary, and the ECR
# repositories. Everything is in us-east-1 (criterion 3). Running it again changes
# nothing (criterion 4). See README.md for the two-step first run.

provider "aws" {
  region              = var.aws_region
  allowed_account_ids = [var.aws_account_id]
  default_tags { tags = { Project = "Froop", Component = "bootstrap" } }
}

locals {
  account      = var.aws_account_id
  oidc_url     = "token.actions.githubusercontent.com"
  provider_arn = var.create_github_oidc_provider ? aws_iam_openid_connect_provider.github[0].arn : data.aws_iam_openid_connect_provider.github[0].arn
  repo         = var.github_repository
  # Both subject forms: by name, and the immutable owner@id/repo@id form GitHub sends when the
  # repository has immutable subject claims turned on.
  repos = compact([var.github_repository, var.github_repository_immutable])
}

# --- Terraform state (OPS-001) ---------------------------------------------------------------

resource "aws_s3_bucket" "state" {
  bucket = "froop-tfstate-${local.account}"
  lifecycle { prevent_destroy = true }
}

resource "aws_s3_bucket_versioning" "state" {
  bucket = aws_s3_bucket.state.id
  versioning_configuration { status = "Enabled" }
}

resource "aws_s3_bucket_server_side_encryption_configuration" "state" {
  bucket = aws_s3_bucket.state.id
  rule {
    apply_server_side_encryption_by_default { sse_algorithm = "AES256" }
  }
}

resource "aws_s3_bucket_public_access_block" "state" {
  bucket                  = aws_s3_bucket.state.id
  block_public_acls       = true
  block_public_policy     = true
  ignore_public_acls      = true
  restrict_public_buckets = true
}

resource "aws_s3_bucket_ownership_controls" "state" {
  bucket = aws_s3_bucket.state.id
  rule { object_ownership = "BucketOwnerEnforced" }
}

resource "aws_s3_bucket_policy" "state" {
  bucket = aws_s3_bucket.state.id
  policy = jsonencode({ Version = "2012-10-17", Statement = [{
    Sid       = "DenyInsecureTransport", Effect = "Deny", Principal = "*", Action = "s3:*",
    Resource  = [aws_s3_bucket.state.arn, "${aws_s3_bucket.state.arn}/*"],
    Condition = { Bool = { "aws:SecureTransport" = "false" } }
  }] })
  depends_on = [aws_s3_bucket_public_access_block.state]
}

# --- GitHub OIDC: the account already has a provider for this URL (an account can hold one) --

data "aws_iam_openid_connect_provider" "github" {
  count = var.create_github_oidc_provider ? 0 : 1
  url   = "https://${local.oidc_url}"
}

resource "aws_iam_openid_connect_provider" "github" {
  count          = var.create_github_oidc_provider ? 1 : 0
  url            = "https://${local.oidc_url}"
  client_id_list = ["sts.amazonaws.com"]
}

# --- The permissions boundary every froop- role carries (OPS-T11 criterion 6) ------------------

resource "aws_iam_policy" "boundary" {
  name        = "froop-boundary"
  description = "The most any Froop Lambda or Scheduler role can do. Each role's own policy narrows it to named resources."
  policy = jsonencode({ Version = "2012-10-17", Statement = [
    # iam-check: allow-wildcard permissions boundary: it only caps what each role's own scoped policy grants
    { Sid = "RuntimeServices", Effect = "Allow", Resource = "*", Action = [
      "logs:CreateLogGroup", "logs:CreateLogStream", "logs:PutLogEvents",
      "dynamodb:GetItem", "dynamodb:BatchGetItem", "dynamodb:Query", "dynamodb:PutItem", "dynamodb:UpdateItem",
      "dynamodb:DeleteItem", "dynamodb:BatchWriteItem", "dynamodb:ConditionCheckItem", "dynamodb:DescribeTable",
      # JDM-T10: the Matcher's hourly recovery sweep pages the table with Scan (a role still grants it per table).
      "dynamodb:Scan",
      "s3:GetObject", "s3:PutObject", "s3:DeleteObject", "s3:ListBucket",
      "sqs:SendMessage", "sqs:ReceiveMessage", "sqs:DeleteMessage", "sqs:GetQueueAttributes", "sqs:ChangeMessageVisibility",
      "lambda:InvokeFunction", "ses:SendRawEmail", "ses:SendEmail",
      "bedrock:InvokeModel", "bedrock:InvokeModelWithResponseStream",
      # JDM-T06: the Matcher may count tokens before it reserves spend (JDM-I04); without it, it falls back to a byte bound.
      "bedrock:CountTokens",
      "secretsmanager:GetSecretValue", "cloudwatch:PutMetricData",
    ] },
    # WEB-T05: the API reads a student's email from Cognito on first sign-in. Pool IDs are random, so any pool in this account.
    { Sid = "ReadAStudentsEmail", Effect = "Allow", Action = ["cognito-idp:AdminGetUser"],
    Resource = "arn:aws:cognito-idp:${var.aws_region}:${local.account}:userpool/*" },
    { Sid = "NeverIam", Effect = "Deny", Resource = "*", Action = ["iam:*", "organizations:*", "account:*"] },
  ] })
}

# --- The deploy role: CI on main, through the froop-dev environment (OPS-005, OPS-T11 criterion 5) --

resource "aws_iam_role" "deploy" {
  name                 = "froop-github-deploy"
  max_session_duration = 3600
  assume_role_policy = jsonencode({ Version = "2012-10-17", Statement = [{
    Effect = "Allow", Principal = { Federated = local.provider_arn }, Action = "sts:AssumeRoleWithWebIdentity",
    Condition = {
      StringEquals = {
        "${local.oidc_url}:aud" = "sts.amazonaws.com"
        # Only the environment's subject: GitHub limits froop-dev to main, so a job outside it can't deploy.
        "${local.oidc_url}:sub" = [for r in local.repos : "repo:${r}:environment:${var.deploy_environment}"]
      }
    }
  }] })
}

resource "aws_iam_policy" "deploy" {
  name   = "froop-github-deploy"
  policy = data.aws_iam_policy_document.deploy.json
}

resource "aws_iam_role_policy_attachment" "deploy" {
  role       = aws_iam_role.deploy.name
  policy_arn = aws_iam_policy.deploy.arn
}

# --- The plan role: read-only, for pull requests ------------------------------------------------

resource "aws_iam_role" "plan" {
  name                 = "froop-github-plan"
  max_session_duration = 3600
  assume_role_policy = jsonencode({ Version = "2012-10-17", Statement = [{
    Effect = "Allow", Principal = { Federated = local.provider_arn }, Action = "sts:AssumeRoleWithWebIdentity",
    Condition = {
      StringEquals = {
        "${local.oidc_url}:aud" = "sts.amazonaws.com"
        "${local.oidc_url}:sub" = [for r in local.repos : "repo:${r}:pull_request"]
      }
    }
  }] })
}

resource "aws_iam_role_policy_attachment" "plan_read_only" {
  role       = aws_iam_role.plan.name
  policy_arn = "arn:aws:iam::aws:policy/ReadOnlyAccess"
}

resource "aws_iam_role_policy" "plan" {
  role   = aws_iam_role.plan.id
  name   = "froop-github-plan"
  policy = data.aws_iam_policy_document.plan.json
}

# --- The smoke role: OPS-T15's smoke.yml, through the froop-dev environment (OPS-T14, OPS-T15) ----

resource "aws_iam_role" "smoke" {
  name                 = "froop-github-smoke"
  max_session_duration = 3600
  assume_role_policy = jsonencode({ Version = "2012-10-17", Statement = [{
    Effect = "Allow", Principal = { Federated = local.provider_arn }, Action = "sts:AssumeRoleWithWebIdentity",
    Condition = {
      StringEquals = {
        "${local.oidc_url}:aud" = "sts.amazonaws.com"
        # Same subject as the deploy role: only a job in froop-dev (limited to main) gets it.
        "${local.oidc_url}:sub" = [for r in local.repos : "repo:${r}:environment:${var.deploy_environment}"]
      }
    }
  }] })
}

# The read-only plan after the smoke steps (OPS-T15 criterion 4) reads every resource dev has.
resource "aws_iam_role_policy_attachment" "smoke_read_only" {
  role       = aws_iam_role.smoke.name
  policy_arn = "arn:aws:iam::aws:policy/ReadOnlyAccess"
}

resource "aws_iam_role_policy" "smoke" {
  role   = aws_iam_role.smoke.id
  name   = "froop-github-smoke"
  policy = data.aws_iam_policy_document.smoke.json
}

# --- ECR: one repository per Lambda (OPS-004), each keeping its last images (criterion 2) ------

resource "aws_ecr_repository" "this" {
  for_each             = toset(var.ecr_repositories)
  name                 = "froop-${each.value}"
  image_tag_mutability = "IMMUTABLE"
  image_scanning_configuration { scan_on_push = true }
}

resource "aws_ecr_lifecycle_policy" "this" {
  for_each   = aws_ecr_repository.this
  repository = each.value.name
  policy = jsonencode({ rules = [{
    rulePriority = 1, description = "Keep the last ${lookup(var.ecr_keep_images, each.key, var.ecr_keep_images_default)} images",
    selection    = { tagStatus = "any", countType = "imageCountMoreThan", countNumber = lookup(var.ecr_keep_images, each.key, var.ecr_keep_images_default) },
    action       = { type = "expire" }
  }] })
}
