# The ops module (mocked provider, no AWS): the alarm topic (OPS-T03), the dashboard and the
# Bedrock spend alarms (OPS-T08), and the monthly budget alert (OPS-T09).
mock_provider "aws" {
  mock_resource "aws_sns_topic" {
    defaults = { arn = "arn:aws:sns:us-east-1:123456789012:froop-dev-alarms" }
  }
  mock_data "aws_caller_identity" {
    defaults = { account_id = "123456789012" }
  }
  mock_data "aws_region" {
    defaults = { region = "us-east-1" }
  }
}

variables {
  bedrock_caps_usd = { user_hour = 1, platform_hour = 5, platform_day = 1.5 }
}

run "alarm_topic" {
  command = apply
  assert {
    condition     = aws_sns_topic.alarms.name == "froop-dev-alarms" && output.alarm_topic_arn == aws_sns_topic.alarms.arn
    error_message = "Every module's alarms notify one topic (OPS-I04)."
  }
  assert {
    condition     = length(aws_sns_topic_subscription.email) == 0
    error_message = "No address is subscribed unless tfvars lists it."
  }
}

# OPS-T08 criterion 3: the dashboard shows the OPS-I04 metrics next to queue depth and Lambda errors.
run "t08_3_dashboard" {
  command = apply
  assert {
    condition = alltrue([for name in ["PostingsFound", "Matches", "PdfsRendered", "EmailsSent", "BedrockSpendUSD", "DeferredWork", "InvalidRankingOutput"] :
    strcontains(aws_cloudwatch_dashboard.main.dashboard_body, "\"${name}\"")])
    error_message = "Every froop_log metric is on the dashboard."
  }
  assert {
    condition = (strcontains(aws_cloudwatch_dashboard.main.dashboard_body, "ApproximateNumberOfMessagesVisible")
      && strcontains(aws_cloudwatch_dashboard.main.dashboard_body, "{AWS/Lambda,FunctionName} MetricName=\\\"Errors\\\"")
    && strcontains(aws_cloudwatch_dashboard.main.dashboard_body, "froop-dev"))
    error_message = "Queue depth and Lambda errors for this environment's resources sit next to them."
  }
  assert {
    condition     = output.dashboard_name == "froop-dev" && strcontains(aws_cloudwatch_dashboard.main.dashboard_body, "\"us-east-1\"")
    error_message = "One dashboard per environment, in its region."
  }
}

# OPS-T08 criterion 4: 80% of the hourly and daily Bedrock caps, read from the cap variables.
run "t08_4_bedrock_alarms_at_80_percent_of_the_caps" {
  command = apply
  variables {
    bedrock_caps_usd = { user_hour = 1, platform_hour = 10, platform_day = 2 }
  }
  assert {
    condition = (aws_cloudwatch_metric_alarm.bedrock_spend["hour"].threshold == 8
      && aws_cloudwatch_metric_alarm.bedrock_spend["hour"].period == 3600
      && aws_cloudwatch_metric_alarm.bedrock_spend["day"].threshold == 1.6
    && aws_cloudwatch_metric_alarm.bedrock_spend["day"].period == 86400)
    error_message = "The alarms fire at 80% of the configured hourly and daily platform caps."
  }
  assert {
    condition = alltrue([for a in aws_cloudwatch_metric_alarm.bedrock_spend :
      a.namespace == "Froop" && a.metric_name == "BedrockSpendUSD" && a.statistic == "Sum"
    && a.alarm_actions == toset([aws_sns_topic.alarms.arn])])
    error_message = "They read froop_log's spend metric and notify the team's topic."
  }
}

run "t08_4_alarm_percent_is_a_setting" {
  command = plan
  variables {
    bedrock_alarm_percent = 50
  }
  assert {
    condition     = aws_cloudwatch_metric_alarm.bedrock_spend["hour"].threshold == 2.5 && aws_cloudwatch_metric_alarm.bedrock_spend["day"].threshold == 0.75
    error_message = "The alarm percentage comes from configuration."
  }
}

# OPS-T09 criterion 1: $50 by default, at 50, 80, and 100% of actual and 100% of forecast spend.
run "t09_1_monthly_budget_defaults" {
  command = apply
  assert {
    condition = (aws_budgets_budget.monthly.limit_amount == "50" && aws_budgets_budget.monthly.limit_unit == "USD"
    && aws_budgets_budget.monthly.time_unit == "MONTHLY" && aws_budgets_budget.monthly.budget_type == "COST")
    error_message = "A $50 monthly cost budget."
  }
  assert {
    condition = (toset([for n in aws_budgets_budget.monthly.notification : "${n.notification_type}:${n.threshold}" if n.threshold_type == "PERCENTAGE"])
    == toset(["ACTUAL:50", "ACTUAL:80", "ACTUAL:100", "FORECASTED:100"]))
    error_message = "Alerts at 50, 80, and 100% of actual spend and 100% of forecast spend."
  }
}

# OPS-T09 criterion 2: every alert goes to the team's topic, which lets AWS Budgets publish.
run "t09_2_alerts_go_to_the_topic" {
  command = apply
  assert {
    condition     = alltrue([for n in aws_budgets_budget.monthly.notification : n.subscriber_sns_topic_arns == toset([aws_sns_topic.alarms.arn])])
    error_message = "Every budget alert notifies the alarm topic."
  }
  assert {
    condition = anytrue([for s in jsondecode(aws_sns_topic_policy.alarms.policy).Statement :
      s.Action == "sns:Publish" && contains(s.Principal.Service, "budgets.amazonaws.com")
    && s.Condition.StringEquals["aws:SourceAccount"] == "123456789012"])
    error_message = "The topic policy lets this account's budgets publish."
  }
  assert {
    condition = anytrue([for s in jsondecode(aws_sns_topic_policy.alarms.policy).Statement :
    s.Action == "sns:Publish" && contains(s.Principal.Service, "cloudwatch.amazonaws.com")])
    error_message = "CloudWatch alarms can still publish."
  }
}

# OPS-T09 criterion 3: the amount and the percentages are variables; no code change.
run "t09_3_amount_is_configuration" {
  command = plan
  variables {
    monthly_budget_usd    = 75
    budget_alert_percents = [90]
  }
  assert {
    condition = (aws_budgets_budget.monthly.limit_amount == "75"
    && length(aws_budgets_budget.monthly.notification) == 2)
    error_message = "Editing tfvars changes the budget."
  }
}

run "t09_3_rejects_a_zero_budget" {
  command = plan
  variables {
    monthly_budget_usd = 0
  }
  expect_failures = [var.monthly_budget_usd]
}
