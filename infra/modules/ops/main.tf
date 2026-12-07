# The ops module: the alarm topic every module's alarms notify (OPS-I04, from OPS-T03), the
# dashboard and the Bedrock spend alarms (OPS-T08, in observability.tf), and the monthly budget
# alert (OPS-T09, in budget.tf).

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
  description = "OPS-009: the monthly AWS budget alert, used by OPS-T09."
  type        = number
  default     = 50
  validation {
    condition     = var.monthly_budget_usd > 0
    error_message = "The monthly budget is a positive number of US dollars."
  }
}

variable "budget_alert_percents" {
  description = "OPS-009: alert at these percentages of the monthly budget, used by OPS-T09."
  type        = list(number)
  default     = [50, 80, 100]
  validation {
    condition     = length(var.budget_alert_percents) > 0 && alltrue([for p in var.budget_alert_percents : p > 0])
    error_message = "List at least one positive percentage."
  }
}

resource "aws_sns_topic" "alarms" {
  name = "${var.name_prefix}-alarms"
}

data "aws_caller_identity" "current" {}

# OPS-T09 criterion 2: AWS Budgets publishes to the topic only if its policy names budgets.amazonaws.com.
# Setting a policy replaces the default one, so the account's own access and CloudWatch alarms stay listed.
resource "aws_sns_topic_policy" "alarms" {
  arn = aws_sns_topic.alarms.arn
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Sid       = "AccountOwnerManages"
        Effect    = "Allow"
        Principal = { AWS = "arn:aws:iam::${data.aws_caller_identity.current.account_id}:root" }
        Action = ["sns:GetTopicAttributes", "sns:SetTopicAttributes", "sns:AddPermission", "sns:RemovePermission",
        "sns:DeleteTopic", "sns:Subscribe", "sns:ListSubscriptionsByTopic", "sns:Publish"]
        Resource = aws_sns_topic.alarms.arn
      },
      {
        Sid       = "AlarmsAndBudgetsPublish"
        Effect    = "Allow"
        Principal = { Service = ["cloudwatch.amazonaws.com", "budgets.amazonaws.com"] }
        Action    = "sns:Publish"
        Resource  = aws_sns_topic.alarms.arn
        Condition = { StringEquals = { "aws:SourceAccount" = data.aws_caller_identity.current.account_id } }
      },
    ]
  })
}

resource "aws_sns_topic_subscription" "email" {
  for_each  = toset(nonsensitive(var.alarm_email_addresses))
  topic_arn = aws_sns_topic.alarms.arn
  protocol  = "email"
  endpoint  = each.value
}

output "alarm_topic_arn" { value = aws_sns_topic.alarms.arn }
