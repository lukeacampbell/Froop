# OPS-T08 criteria 3 and 4 (OPS-I04): the dashboard, and the Bedrock cap alarms.
#
# The metrics come from libs/froop_logging (METRICS); scripts/test_observability.py keeps the
# names here in step with it. The other alarms OPS-T08 lists (DLQ depth, scrape errors,
# API 5xx, SES bounces) live in the module that owns each resource (OPS-I01), and the same
# test checks that each exists and notifies the alarm topic.

variable "bedrock_caps_micro_usd" {
  description = "OPS-002 and OPS-010: the platform's Bedrock caps in whole micro-USD (dev's local.bedrock_caps_micro_usd). Null skips the cap alarms."
  type = object({
    platform_hour = number
    platform_day  = number
  })
  default = null
}

variable "bedrock_alarm_percent" {
  description = "OPS-002 and OPS-010: alarm when Bedrock spend reaches this percentage of the hourly or daily cap."
  type        = number
  default     = 80
  validation {
    condition     = var.bedrock_alarm_percent > 0 && var.bedrock_alarm_percent <= 100
    error_message = "bedrock_alarm_percent is above 0 and at most 100."
  }
}

data "aws_region" "current" {}

locals {
  bedrock_metric = { namespace = "Froop/Bedrock", name = "BedrockSpendMicroUsd" }

  # The two windows OPS-002 (hour) and OPS-010 (day) cap. A CloudWatch period of a day is the
  # last 24 hours, not the UTC day the cap counts, so the daily alarm can fire a little early.
  bedrock_alarms = var.bedrock_caps_micro_usd == null ? {} : {
    hourly = { period = 3600, cap = var.bedrock_caps_micro_usd.platform_hour, cap_name = "hourly (OPS-002)" }
    daily  = { period = 86400, cap = var.bedrock_caps_micro_usd.platform_day, cap_name = "daily (OPS-010)" }
  }

  region = data.aws_region.current.region
  # Every Froop resource name starts with the prefix, so a search by it finds this environment's.
  search_name = "\"${var.name_prefix}\""

  counts = [
    { title = "Postings found", namespace = "Froop/Discovery", name = "PostingsFound" },
    { title = "Matches", namespace = "Froop/Matcher", name = "Matches" },
    { title = "PDFs rendered", namespace = "Froop/Delivery", name = "PdfsRendered" },
    { title = "Emails sent", namespace = "Froop/Delivery", name = "EmailsSent" },
    { title = "Deferred work", namespace = "Froop/Bedrock", name = "DeferredWork" },
    { title = "Invalid ranking output", namespace = "Froop/Matcher", name = "InvalidRankingOutput" },
  ]

  count_widgets = [for i, m in local.counts : {
    type   = "metric"
    x      = (i % 3) * 8
    y      = floor(i / 3) * 6
    width  = 8
    height = 6
    properties = {
      title   = m.title
      region  = local.region
      stat    = "Sum"
      period  = 3600
      view    = "timeSeries"
      metrics = [[m.namespace, m.name]]
    }
  }]

  bedrock_widget = {
    type   = "metric"
    x      = 0
    y      = 12
    width  = 12
    height = 6
    properties = {
      title   = "Bedrock spend per hour (micro-USD)"
      region  = local.region
      stat    = "Sum"
      period  = 3600
      view    = "timeSeries"
      metrics = [[local.bedrock_metric.namespace, local.bedrock_metric.name]]
      annotations = {
        horizontal = var.bedrock_caps_micro_usd == null ? [] : [
          { label = "Hourly platform cap", value = var.bedrock_caps_micro_usd.platform_hour },
          { label = "${var.bedrock_alarm_percent}% alarm", value = var.bedrock_caps_micro_usd.platform_hour * var.bedrock_alarm_percent / 100 },
        ]
      }
    }
  }

  search_widgets = [
    { title = "Queue depth (visible messages, including DLQs)", x = 12, y = 12, stat = "Maximum",
    expression = "SEARCH('{AWS/SQS,QueueName} MetricName=\"ApproximateNumberOfMessagesVisible\" ${local.search_name}', 'Maximum', 300)" },
    { title = "Lambda errors", x = 0, y = 18, stat = "Sum",
    expression = "SEARCH('{AWS/Lambda,FunctionName} MetricName=\"Errors\" ${local.search_name}', 'Sum', 300)" },
    { title = "API 5xx", x = 12, y = 18, stat = "Sum",
    expression = "SEARCH('{AWS/ApiGateway,ApiId} MetricName=\"5xx\"', 'Sum', 300)" },
  ]

  search_widget_bodies = [for w in local.search_widgets : {
    type   = "metric"
    x      = w.x
    y      = w.y
    width  = 12
    height = 6
    properties = {
      title   = w.title
      region  = local.region
      stat    = w.stat
      period  = 300
      view    = "timeSeries"
      metrics = [[{ expression = w.expression, id = "e1", label = "" }]]
    }
  }]
}

resource "aws_cloudwatch_dashboard" "main" {
  dashboard_name = var.name_prefix
  dashboard_body = jsonencode({ widgets = concat(local.count_widgets, [local.bedrock_widget], local.search_widget_bodies) })
}

resource "aws_cloudwatch_metric_alarm" "bedrock_cap" {
  for_each            = local.bedrock_alarms
  alarm_name          = "${var.name_prefix}-bedrock-${each.key}-cap"
  alarm_description   = "Bedrock spend reached ${var.bedrock_alarm_percent}% of the ${each.value.cap_name} platform cap. Work is deferred at 100%."
  namespace           = local.bedrock_metric.namespace
  metric_name         = local.bedrock_metric.name
  statistic           = "Sum"
  period              = each.value.period
  evaluation_periods  = 1
  threshold           = each.value.cap * var.bedrock_alarm_percent / 100
  comparison_operator = "GreaterThanOrEqualToThreshold"
  treat_missing_data  = "notBreaching"
  alarm_actions       = [aws_sns_topic.alarms.arn]
}

output "dashboard_name" { value = aws_cloudwatch_dashboard.main.dashboard_name }
