# The ops module: the alarm topic every module's alarms notify (OPS-I04, OPS-T03) and
# the monthly budget alert (OPS-009, OPS-T09). OPS-T08 adds the dashboard and shared
# alarms here.

variable "name_prefix" {
  type    = string
  default = "froop-dev"
  validation {
    condition     = can(regex("^froop-[a-z0-9-]{1,25}$", var.name_prefix))
    error_message = "Use a short froop- prefixed resource name."
  }
}

variable "alarm_email_addresses" {
  description = "Who gets alarm emails. Each address confirms its subscription once. Kept in tfvars, never in code."
  type        = list(string)
  default     = []
  sensitive   = true
}

variable "monthly_budget_usd" {
  description = "OPS-009: the monthly AWS cost budget, in US dollars. Alerts only; it never stops spending."
  type        = number
  default     = 50
  validation {
    condition     = var.monthly_budget_usd > 0
    error_message = "monthly_budget_usd must be more than 0."
  }
}

variable "budget_alert_percents" {
  description = "OPS-009: alert when actual spend passes these percentages of monthly_budget_usd. A forecast alert at 100 percent is always added."
  type        = list(number)
  default     = [50, 80, 100]
  validation {
    # AWS Budgets allows five notifications per budget; the forecast alert takes one.
    condition = (
      length(var.budget_alert_percents) <= 4 &&
      length(distinct(var.budget_alert_percents)) == length(var.budget_alert_percents) &&
      alltrue([for p in var.budget_alert_percents : p > 0 && p <= 1000])
    )
    error_message = "Give at most four distinct percentages, each above 0 and at most 1000."
  }
}

resource "aws_sns_topic" "alarms" {
  name = "${var.name_prefix}-alarms"
}

resource "aws_sns_topic_subscription" "email" {
  for_each  = toset(nonsensitive(var.alarm_email_addresses))
  topic_arn = aws_sns_topic.alarms.arn
  protocol  = "email"
  endpoint  = each.value
}

data "aws_caller_identity" "current" {}

# Replacing a topic's policy drops its default, so the first statement restates it (the
# account's own services, such as CloudWatch alarms, publish as before). The second lets
# AWS Budgets publish, only for this account's budgets.
data "aws_iam_policy_document" "alarms" {
  statement {
    sid = "AccountDefault"
    actions = ["sns:GetTopicAttributes", "sns:SetTopicAttributes", "sns:AddPermission", "sns:RemovePermission",
    "sns:DeleteTopic", "sns:Subscribe", "sns:ListSubscriptionsByTopic", "sns:Publish"]
    resources = [aws_sns_topic.alarms.arn]
    principals {
      type        = "AWS"
      identifiers = ["*"]
    }
    condition {
      test     = "StringEquals"
      variable = "AWS:SourceOwner"
      values   = [data.aws_caller_identity.current.account_id]
    }
  }
  statement {
    sid       = "BudgetsPublish"
    actions   = ["sns:Publish"]
    resources = [aws_sns_topic.alarms.arn]
    principals {
      type        = "Service"
      identifiers = ["budgets.amazonaws.com"]
    }
    condition {
      test     = "StringEquals"
      variable = "aws:SourceAccount"
      values   = [data.aws_caller_identity.current.account_id]
    }
  }
}

resource "aws_sns_topic_policy" "alarms" {
  arn    = aws_sns_topic.alarms.arn
  policy = data.aws_iam_policy_document.alarms.json
}

# OPS-T09 (OPS-009): total AWS spend for the month, alerting on actual spend at each
# percentage and on forecast spend at 100 percent. Changing either is a tfvars edit.
resource "aws_budgets_budget" "monthly" {
  name         = "${var.name_prefix}-monthly"
  budget_type  = "COST"
  limit_amount = tostring(var.monthly_budget_usd)
  limit_unit   = "USD"
  time_unit    = "MONTHLY"

  dynamic "notification" {
    for_each = var.budget_alert_percents
    content {
      comparison_operator       = "GREATER_THAN"
      threshold                 = notification.value
      threshold_type            = "PERCENTAGE"
      notification_type         = "ACTUAL"
      subscriber_sns_topic_arns = [aws_sns_topic.alarms.arn]
    }
  }

  notification {
    comparison_operator       = "GREATER_THAN"
    threshold                 = 100
    threshold_type            = "PERCENTAGE"
    notification_type         = "FORECASTED"
    subscriber_sns_topic_arns = [aws_sns_topic.alarms.arn]
  }

  # Budgets checks it may publish when the notification is saved.
  depends_on = [aws_sns_topic_policy.alarms]
}

output "budget_name" { value = aws_budgets_budget.monthly.name }
output "alarm_topic_arn" { value = aws_sns_topic.alarms.arn }
