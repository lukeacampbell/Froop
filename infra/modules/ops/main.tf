# OPS-T03 skeleton for the ops module: the alarm topic every module's alarms notify
# (OPS-I04), and the budget inputs. OPS-T08 adds the dashboard and shared alarms here,
# and OPS-T09 the monthly budget alert.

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
}

variable "budget_alert_percents" {
  description = "OPS-009: alert at these percentages of the monthly budget, used by OPS-T09."
  type        = list(number)
  default     = [50, 80, 100]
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

output "alarm_topic_arn" { value = aws_sns_topic.alarms.arn }
