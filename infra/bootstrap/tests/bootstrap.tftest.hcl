# OPS-T02: plan and mock-apply checks (mocked provider, no AWS, no credentials).
mock_provider "aws" {
  mock_data "aws_iam_openid_connect_provider" {
    defaults = { arn = "arn:aws:iam::123456789012:oidc-provider/token.actions.githubusercontent.com" }
  }
  mock_data "aws_iam_policy_document" {
    defaults = { json = "{\"Version\":\"2012-10-17\",\"Statement\":[]}" }
  }
  mock_resource "aws_s3_bucket" {
    defaults = { arn = "arn:aws:s3:::froop-tfstate-123456789012" }
  }
  mock_resource "aws_iam_policy" {
    defaults = { arn = "arn:aws:iam::123456789012:policy/froop-boundary" }
  }
  mock_resource "aws_iam_role" {
    defaults = { arn = "arn:aws:iam::123456789012:role/froop-github-deploy" }
  }
}

variables {
  aws_account_id = "123456789012"
}

run "criterion_1_state_roles_and_repositories" {
  command = plan
  assert {
    condition     = aws_s3_bucket.state.bucket == "froop-tfstate-123456789012" && aws_s3_bucket_versioning.state.versioning_configuration[0].status == "Enabled"
    error_message = "A versioned state bucket."
  }
  assert {
    condition     = one(aws_s3_bucket_server_side_encryption_configuration.state.rule).apply_server_side_encryption_by_default[0].sse_algorithm == "AES256" && aws_s3_bucket_public_access_block.state.block_public_policy
    error_message = "Encrypted and private."
  }
  assert {
    condition     = length(aws_iam_openid_connect_provider.github) == 0 && length(data.aws_iam_openid_connect_provider.github) == 1
    error_message = "The account's existing GitHub OIDC provider is read, not created."
  }
  assert {
    condition     = toset(keys(aws_ecr_repository.this)) == toset(["api", "scraper", "renderer", "parser", "matcher", "notifier", "dispatcher"])
    error_message = "Seven ECR repositories."
  }
  assert {
    condition     = aws_iam_role.deploy.name == "froop-github-deploy" && aws_iam_role.plan.name == "froop-github-plan"
    error_message = "A deploy role and a read-only plan role."
  }
}

run "criterion_2_ecr_keeps_the_last_10_images" {
  command = apply
  assert {
    condition     = alltrue([for p in aws_ecr_lifecycle_policy.this : jsondecode(p.policy).rules[0].selection.countNumber == 10])
    error_message = "Each repository keeps its last 10 images."
  }
}

run "renderer_retention_can_differ" {
  command = apply
  variables { ecr_keep_images = { renderer = 3 } }
  assert {
    condition     = jsondecode(aws_ecr_lifecycle_policy.this["renderer"].policy).rules[0].selection.countNumber == 3 && jsondecode(aws_ecr_lifecycle_policy.this["api"].policy).rules[0].selection.countNumber == 10
    error_message = "OPS-015's renderer override is a setting."
  }
}

run "criterion_3_only_us_east_1" {
  command = plan
  variables { aws_region = "us-west-2" }
  expect_failures = [var.aws_region]
}

run "trust_is_limited_to_this_repository" {
  command = apply
  assert {
    condition     = jsondecode(aws_iam_role.deploy.assume_role_policy).Statement[0].Condition.StringEquals["token.actions.githubusercontent.com:sub"] == ["repo:lukeacampbell/Froop:environment:froop-dev", "repo:lukeacampbell@174220044/Froop@1445053829:environment:froop-dev"]
    error_message = "OPS-T11 criterion 5: only the froop-dev environment (limited to main) can deploy; no branch or pull request subject."
  }
  assert {
    condition     = strcontains(aws_iam_role.plan.assume_role_policy, "repo:lukeacampbell/Froop:pull_request")
    error_message = "OPS-T11 criterion 5: pull requests get only the plan role."
  }
}

run "the_boundary_never_grants_iam" {
  command = apply
  assert {
    condition     = strcontains(aws_iam_policy.boundary.policy, "\"iam:*\"") && strcontains(aws_iam_policy.boundary.policy, "Deny") && strcontains(aws_iam_policy.boundary.policy, "bedrock:InvokeModel")
    error_message = "OPS-T11 criterion 6: froop-boundary allows the runtime services and denies IAM."
  }
}

run "the_boundary_lets_the_api_read_a_students_email" {
  command = apply
  assert {
    condition = one([for s in jsondecode(aws_iam_policy.boundary.policy).Statement : s if s.Sid == "ReadAStudentsEmail"]) == {
      Sid      = "ReadAStudentsEmail", Effect = "Allow", Action = ["cognito-idp:AdminGetUser"]
      Resource = "arn:aws:cognito-idp:us-east-1:${var.aws_account_id}:userpool/*"
    }
    error_message = "WEB-T05's API role needs cognito-idp:AdminGetUser inside froop-boundary, limited to this account's user pools."
  }
}

run "the_boundary_allows_the_matchers_scan_and_token_count" {
  command = plan
  assert {
    condition = alltrue([for a in ["dynamodb:Scan", "bedrock:CountTokens"] :
    contains(one([for s in jsondecode(aws_iam_policy.boundary.policy).Statement : s if s.Sid == "RuntimeServices"]).Action, a)])
    error_message = "JDM-T10's recovery sweep needs dynamodb:Scan, and JDM-T06 may call bedrock:CountTokens, inside froop-boundary."
  }
}

run "ops_t15_criterion_2_the_smoke_role_trusts_only_froop_dev" {
  command = apply
  assert {
    condition     = aws_iam_role.smoke.name == "froop-github-smoke" && jsondecode(aws_iam_role.smoke.assume_role_policy).Statement[0].Condition.StringEquals["token.actions.githubusercontent.com:sub"] == ["repo:lukeacampbell/Froop:environment:froop-dev", "repo:lukeacampbell@174220044/Froop@1445053829:environment:froop-dev"]
    error_message = "OPS-T15 criterion 2: only a job in the froop-dev environment (limited to main) gets the smoke role; never a pull request."
  }
  assert {
    condition     = !strcontains(aws_iam_role.smoke.assume_role_policy, "pull_request")
    error_message = "OPS-T15 criterion 1: never on a pull request."
  }
  assert {
    condition     = aws_iam_role_policy_attachment.smoke_read_only.policy_arn == "arn:aws:iam::aws:policy/ReadOnlyAccess"
    error_message = "The read-only plan after the smoke steps needs read access."
  }
}
