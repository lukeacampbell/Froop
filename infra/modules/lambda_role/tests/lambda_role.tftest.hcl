# OPS-T07 criterion 1: the reusable role pattern (mocked provider, no AWS).
mock_provider "aws" {
  mock_resource "aws_cloudwatch_log_group" {
    defaults = { arn = "arn:aws:logs:us-east-1:123456789012:log-group:/aws/lambda/froop-dev-matcher" }
  }
}

variables {
  function_name            = "froop-dev-matcher"
  permissions_boundary_arn = "arn:aws:iam::123456789012:policy/froop-boundary"
  statements               = [{ Effect = "Allow", Action = ["dynamodb:GetItem"], Resource = "arn:aws:dynamodb:us-east-1:123456789012:table/froop-dev" }]
}

run "one_role_per_function" {
  command = apply
  assert {
    condition     = aws_iam_role.this.name == "froop-dev-matcher" && aws_iam_role.this.permissions_boundary == var.permissions_boundary_arn
    error_message = "Each function gets its own froop- role inside the permissions boundary."
  }
  assert {
    condition     = aws_cloudwatch_log_group.this.retention_in_days == 14
    error_message = "Logs are kept 14 days (OPS-015)."
  }
  assert {
    condition     = strcontains(aws_iam_role_policy.this.policy, "table/froop-dev") && strcontains(aws_iam_role_policy.this.policy, "log-group:/aws/lambda/froop-dev-matcher:*") && !strcontains(aws_iam_role_policy.this.policy, "\"Resource\":\"*\"")
    error_message = "The policy holds the logs statement and the caller's statements, each with its own ARN."
  }
}

run "names_start_with_froop" {
  command = plan
  variables { function_name = "matcher" }
  expect_failures = [var.function_name]
}
