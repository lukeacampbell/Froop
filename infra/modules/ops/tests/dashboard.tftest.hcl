# OPS-T08 criteria 3 and 4: the dashboard and the Bedrock cap alarms (mocked provider, no AWS).
mock_provider "aws" {
  mock_resource "aws_sns_topic" {
    defaults = { arn = "arn:aws:sns:us-east-1:123456789012:froop-dev-alarms" }
  }
  mock_data "aws_region" {
    defaults = { region = "us-east-1" }
  }
  mock_data "aws_caller_identity" {
    defaults = { account_id = "123456789012" }
  }
  mock_data "aws_iam_policy_document" {
    defaults = { json = "{}" }
  }
}

variables {
  bedrock_caps_micro_usd = { platform_hour = 5000000, platform_day = 1500000 }
}

# Criterion 3: the dashboard shows every OPS-T08 metric next to queue depth and Lambda errors.
run "criterion_3_dashboard_shows_the_metrics_queue_depth_and_lambda_errors" {
  command = apply
  assert {
    condition     = aws_cloudwatch_dashboard.main.dashboard_name == "froop-dev" && output.dashboard_name == "froop-dev"
    error_message = "One dashboard per environment, named by the prefix."
  }
  assert {
    condition = toset(flatten([for w in jsondecode(aws_cloudwatch_dashboard.main.dashboard_body).widgets :
      [for m in w.properties.metrics : m[1] if length(m) == 2 && can(tostring(m[1]))]])) == toset([
      "PostingsFound", "Matches", "PdfsRendered", "EmailsSent", "DeferredWork", "InvalidRankingOutput", "BedrockSpendMicroUsd",
    ])
    error_message = "Every metric OPS-T08 criterion 2 names is on the dashboard."
  }
  assert {
    condition     = strcontains(aws_cloudwatch_dashboard.main.dashboard_body, "ApproximateNumberOfMessagesVisible") && strcontains(aws_cloudwatch_dashboard.main.dashboard_body, "MetricName=\\\"Errors\\\"")
    error_message = "Queue depth and Lambda errors sit next to the metrics."
  }
  assert {
    condition     = alltrue([for w in jsondecode(aws_cloudwatch_dashboard.main.dashboard_body).widgets : w.properties.region == "us-east-1"])
    error_message = "Every widget reads us-east-1 (OPS-006)."
  }
}

# Criterion 4: 80 percent of the hourly and daily Bedrock caps alarm to the team's topic.
run "criterion_4_bedrock_cap_alarms_at_80_percent" {
  command = apply
  assert {
    condition     = aws_cloudwatch_metric_alarm.bedrock_cap["hourly"].threshold == 4000000 && aws_cloudwatch_metric_alarm.bedrock_cap["hourly"].period == 3600
    error_message = "The hourly alarm is at 80% of the hourly platform cap."
  }
  assert {
    condition     = aws_cloudwatch_metric_alarm.bedrock_cap["daily"].threshold == 1200000 && aws_cloudwatch_metric_alarm.bedrock_cap["daily"].period == 86400
    error_message = "The daily alarm is at 80% of the daily platform cap."
  }
  assert {
    condition = alltrue([for a in aws_cloudwatch_metric_alarm.bedrock_cap : a.alarm_actions == toset([aws_sns_topic.alarms.arn]) &&
    a.namespace == "Froop/Bedrock" && a.metric_name == "BedrockSpendMicroUsd" && a.statistic == "Sum" && length(coalesce(a.dimensions, {})) == 0])
    error_message = "Both alarms read the all-callers Bedrock spend metric and notify the alarm topic."
  }
}

run "criterion_4_caps_and_percent_come_from_settings" {
  command = apply
  variables {
    bedrock_caps_micro_usd = { platform_hour = 2000000, platform_day = 1000000 }
    bedrock_alarm_percent  = 50
  }
  assert {
    condition     = aws_cloudwatch_metric_alarm.bedrock_cap["hourly"].threshold == 1000000 && aws_cloudwatch_metric_alarm.bedrock_cap["daily"].threshold == 500000
    error_message = "Thresholds follow the configured caps and percentage, never hard-coded values."
  }
}

run "criterion_4_no_caps_no_cap_alarms" {
  command = apply
  variables {
    bedrock_caps_micro_usd = null
  }
  assert {
    condition     = length(aws_cloudwatch_metric_alarm.bedrock_cap) == 0
    error_message = "Without caps there is nothing to alarm on."
  }
}

run "criterion_4_rejects_a_percent_over_100" {
  command = plan
  variables {
    bedrock_alarm_percent = 120
  }
  expect_failures = [var.bedrock_alarm_percent]
}
