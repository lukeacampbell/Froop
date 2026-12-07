# OPS-T08 criteria 3 and 4 (OPS-I04). The metrics come from libs/froop_log (EMF, namespace
# var.metrics_namespace, no dimensions). The DLQ, scrape-error, API 5xx, and SES bounce alarms live
# in the modules that own those resources (OPS-I01) and notify this module's topic; the Bedrock
# spend alarms are here because the spend is the platform's, not one area's.

variable "metrics_namespace" {
  description = "The CloudWatch namespace libs/froop_log writes to (FROOP_METRICS_NAMESPACE)."
  type        = string
  default     = "Froop"
}

variable "bedrock_caps_usd" {
  description = "The Bedrock spend caps in US dollars (OPS-002, OPS-010), as envs/dev's local.bedrock_caps_usd."
  type = object({
    user_hour     = number
    platform_hour = number
    platform_day  = number
  })
}

variable "bedrock_alarm_percent" {
  description = "Alarm when Bedrock spend reaches this percentage of the platform's hourly or daily cap (OPS-002, OPS-010)."
  type        = number
  default     = 80
  validation {
    condition     = var.bedrock_alarm_percent > 0 && var.bedrock_alarm_percent <= 100
    error_message = "A percentage from 1 to 100."
  }
}

data "aws_region" "current" {}

locals {
  bedrock_alarm_usd = {
    hour = { period = 3600, cap = var.bedrock_caps_usd.platform_hour }
    day  = { period = 86400, cap = var.bedrock_caps_usd.platform_day }
  }
  # Every queue and function is named with the prefix, so a search finds them without each
  # module having to list them here.
  queue_depth_search   = "SEARCH('{AWS/SQS,QueueName} MetricName=\"ApproximateNumberOfMessagesVisible\" QueueName=\"${var.name_prefix}\"', 'Maximum', 300)"
  lambda_errors_search = "SEARCH('{AWS/Lambda,FunctionName} MetricName=\"Errors\" FunctionName=\"${var.name_prefix}\"', 'Sum', 300)"
  region               = data.aws_region.current.region

  dashboard_widgets = [
    {
      type = "metric", x = 0, y = 0, width = 12, height = 6
      properties = {
        title   = "Pipeline (per hour)", region = local.region, view = "timeSeries", stat = "Sum", period = 3600
        metrics = [for name in ["PostingsFound", "Matches", "PdfsRendered", "EmailsSent"] : [var.metrics_namespace, name]]
      }
    },
    {
      type = "metric", x = 12, y = 0, width = 12, height = 6
      properties = {
        title   = "Bedrock spend per hour (USD)", region = local.region, view = "timeSeries", stat = "Sum", period = 3600
        metrics = [[var.metrics_namespace, "BedrockSpendUSD"]]
        annotations = { horizontal = [
          { label = "Hourly platform cap", value = var.bedrock_caps_usd.platform_hour },
          { label = "${var.bedrock_alarm_percent}% alarm", value = local.bedrock_alarm_usd.hour.cap * var.bedrock_alarm_percent / 100 },
        ] }
      }
    },
    {
      type = "metric", x = 0, y = 6, width = 12, height = 6
      properties = {
        title   = "Deferred work and invalid ranking output", region = local.region, view = "timeSeries", stat = "Sum", period = 300
        metrics = [for name in ["DeferredWork", "InvalidRankingOutput"] : [var.metrics_namespace, name]]
      }
    },
    {
      type = "metric", x = 12, y = 6, width = 12, height = 6
      properties = {
        title   = "Queue depth", region = local.region, view = "timeSeries"
        metrics = [[{ expression = local.queue_depth_search, id = "queues" }]]
      }
    },
    {
      type = "metric", x = 0, y = 12, width = 12, height = 6
      properties = {
        title   = "Lambda errors", region = local.region, view = "timeSeries"
        metrics = [[{ expression = local.lambda_errors_search, id = "errors" }]]
      }
    },
  ]
}

resource "aws_cloudwatch_dashboard" "main" {
  dashboard_name = var.name_prefix
  dashboard_body = jsonencode({ widgets = local.dashboard_widgets })
}

# 80% of the hourly and daily platform caps (OPS-002, OPS-010). The daily alarm sums the last 24
# hours, not the UTC day the cap counts, so it can fire a little early, never late.
resource "aws_cloudwatch_metric_alarm" "bedrock_spend" {
  for_each            = local.bedrock_alarm_usd
  alarm_name          = "${var.name_prefix}-bedrock-spend-${each.key}"
  alarm_description   = "Bedrock spend reached ${var.bedrock_alarm_percent}% of the platform ${each.key == "hour" ? "hourly" : "daily"} cap."
  namespace           = var.metrics_namespace
  metric_name         = "BedrockSpendUSD"
  statistic           = "Sum"
  period              = each.value.period
  evaluation_periods  = 1
  threshold           = each.value.cap * var.bedrock_alarm_percent / 100
  comparison_operator = "GreaterThanOrEqualToThreshold"
  treat_missing_data  = "notBreaching"
  alarm_actions       = [aws_sns_topic.alarms.arn]
}

output "dashboard_name" { value = aws_cloudwatch_dashboard.main.dashboard_name }
