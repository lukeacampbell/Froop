# OPS-T09: the monthly budget alert (mocked provider, no AWS). One or more runs per
# acceptance criterion.
mock_provider "aws" {
  mock_resource "aws_sns_topic" {
    defaults = { arn = "arn:aws:sns:us-east-1:123456789012:froop-dev-alarms" }
  }
  mock_data "aws_caller_identity" {
    defaults = { account_id = "123456789012" }
  }
  mock_data "aws_iam_policy_document" {
    defaults = { json = "{}" }
  }
}

# Criterion 1: a $50 cost budget, alerts at 50, 80, and 100 percent of actual spend and
# at 100 percent of forecast spend.
run "criterion_1_default_budget_and_alerts" {
  command = apply
  assert {
    condition = (
      aws_budgets_budget.monthly.name == "froop-dev-monthly" &&
      aws_budgets_budget.monthly.budget_type == "COST" &&
      aws_budgets_budget.monthly.time_unit == "MONTHLY" &&
      aws_budgets_budget.monthly.limit_unit == "USD" &&
      tonumber(aws_budgets_budget.monthly.limit_amount) == 50
    )
    error_message = "The default is a $50 monthly cost budget (OPS-009)."
  }
  assert {
    condition     = toset([for n in aws_budgets_budget.monthly.notification : n.threshold if n.notification_type == "ACTUAL"]) == toset([50, 80, 100])
    error_message = "Actual spend alerts at 50, 80, and 100 percent by default."
  }
  assert {
    condition     = length([for n in aws_budgets_budget.monthly.notification : n if n.notification_type == "FORECASTED" && n.threshold == 100]) == 1
    error_message = "One forecast alert at 100 percent."
  }
  assert {
    condition     = alltrue([for n in aws_budgets_budget.monthly.notification : n.threshold_type == "PERCENTAGE" && n.comparison_operator == "GREATER_THAN"])
    error_message = "Every threshold is a percentage of the budget."
  }
}

# Criterion 2: every alert goes to the team's SNS topic, and the topic lets Budgets
# publish for this account only, while keeping the account's default access.
run "criterion_2_alerts_go_to_the_alarm_topic" {
  command = apply
  assert {
    condition     = alltrue([for n in aws_budgets_budget.monthly.notification : n.subscriber_sns_topic_arns == toset([aws_sns_topic.alarms.arn]) && length(coalesce(n.subscriber_email_addresses, [])) == 0])
    error_message = "Alerts go to the alarm topic only, never straight to an address."
  }
  assert {
    condition     = aws_sns_topic_policy.alarms.arn == aws_sns_topic.alarms.arn
    error_message = "The policy is on the alarm topic."
  }
  assert {
    condition = anytrue([for s in data.aws_iam_policy_document.alarms.statement :
      s.sid == "BudgetsPublish" && toset(s.actions) == toset(["sns:Publish"]) &&
      anytrue([for p in s.principals : p.type == "Service" && contains(tolist(p.identifiers), "budgets.amazonaws.com")]) &&
      anytrue([for c in s.condition : c.variable == "aws:SourceAccount" && contains(tolist(c.values), "123456789012")])
    ])
    error_message = "Budgets may publish to the topic, for this account's budgets only."
  }
  assert {
    condition = anytrue([for s in data.aws_iam_policy_document.alarms.statement :
      s.sid == "AccountDefault" && contains(tolist(s.actions), "sns:Publish") &&
      anytrue([for c in s.condition : c.variable == "AWS:SourceOwner" && contains(tolist(c.values), "123456789012")])
    ])
    error_message = "The topic keeps the default statement, so CloudWatch alarms still publish."
  }
}

# Criterion 3: the amount and percentages come from tfvars, with no code change.
run "criterion_3_amount_and_percents_from_tfvars" {
  command = apply
  variables {
    monthly_budget_usd    = 20
    budget_alert_percents = [25, 90]
  }
  assert {
    condition     = tonumber(aws_budgets_budget.monthly.limit_amount) == 20
    error_message = "The budget amount follows monthly_budget_usd."
  }
  assert {
    condition     = toset([for n in aws_budgets_budget.monthly.notification : n.threshold if n.notification_type == "ACTUAL"]) == toset([25, 90])
    error_message = "Actual alerts follow budget_alert_percents."
  }
  assert {
    condition     = length(aws_budgets_budget.monthly.notification) == 3
    error_message = "The forecast alert is still added."
  }
}

run "criterion_3_rejects_a_zero_budget" {
  command = plan
  variables {
    monthly_budget_usd = 0
  }
  expect_failures = [var.monthly_budget_usd]
}

run "criterion_3_rejects_too_many_or_repeated_percents" {
  command = plan
  variables {
    budget_alert_percents = [50, 50]
  }
  expect_failures = [var.budget_alert_percents]
}

run "criterion_3_rejects_more_than_aws_allows" {
  command = plan
  variables {
    budget_alert_percents = [10, 20, 30, 40, 50]
  }
  expect_failures = [var.budget_alert_percents]
}
