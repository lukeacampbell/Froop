# OPS-T03 criterion 3: every setting is a variable, set in terraform.tfvars (or by CI
# as TF_VAR_*), with no code change needed. Defaults are the agreed values.

# --- Account and naming ---
variable "aws_region" {
  type    = string
  default = "us-east-1"
  validation {
    condition     = var.aws_region == "us-east-1"
    error_message = "OPS-006: everything runs in us-east-1."
  }
}
variable "aws_account_id" {
  type = string
  validation {
    condition     = can(regex("^[0-9]{12}$", var.aws_account_id))
    error_message = "Supply the account owner's 12-digit AWS account ID."
  }
}
variable "name_prefix" {
  type    = string
  default = "froop-dev"
}
variable "permissions_boundary_arn" {
  description = "The froop-boundary policy from infra/bootstrap (OPS-T11 criterion 6)."
  type        = string
  default     = null
}

# --- Images, by digest (OPS-004, OPS-T05). A module whose image is null isn't deployed yet. ---
variable "api_image_uri" {
  type    = string
  default = null
}
variable "scraper_image_uri" {
  type    = string
  default = null
}
variable "parser_image_uri" {
  type    = string
  default = null
}
variable "renderer_image_uri" {
  type    = string
  default = null
}
variable "notifier_image_uri" {
  type    = string
  default = null
}

# --- Data (OPS-T04, OPS-015) ---
variable "table_name" {
  type    = string
  default = null
}
variable "table_deletion_protection" {
  type    = bool
  default = true
}
variable "table_point_in_time_recovery" {
  type    = bool
  default = false
}

# --- Ops (OPS-009, OPS-I04) ---
variable "alarm_email_addresses" {
  type      = list(string)
  default   = []
  sensitive = true
}
variable "monthly_budget_usd" {
  type    = number
  default = 50
}
variable "budget_alert_percents" {
  type    = list(number)
  default = [50, 80, 100]
}
variable "log_retention_days" {
  description = "OPS-015. New modules take it; the existing ones keep 14 days in code until they're changed to read it."
  type        = number
  default     = 14
}

# --- Cost caps (OPS-002, OPS-010), for the reservation package (JDM-T05) ---
variable "cost_cap_user_per_hour" {
  description = "One student's Bedrock spend per UTC hour (OPS-002), in US dollars. Modules get it as local.bedrock_caps_usd; the budget package counts micro-USD (JDM-I04)."
  type        = number
  default     = 1.00
  validation {
    condition     = var.cost_cap_user_per_hour >= 0 && var.cost_cap_user_per_hour * 1000000 == floor(var.cost_cap_user_per_hour * 1000000)
    error_message = "A cap is nonnegative US dollars, in whole micro-USD (at most 6 decimal places)."
  }
}
variable "cost_cap_platform_per_hour" {
  description = "All Bedrock spend per UTC hour (OPS-010), in US dollars. Modules get it as local.bedrock_caps_usd; the budget package counts micro-USD (JDM-I04)."
  type        = number
  default     = 5.00
  validation {
    condition     = var.cost_cap_platform_per_hour >= 0 && var.cost_cap_platform_per_hour * 1000000 == floor(var.cost_cap_platform_per_hour * 1000000)
    error_message = "A cap is nonnegative US dollars, in whole micro-USD (at most 6 decimal places)."
  }
}
variable "cost_cap_platform_per_day" {
  description = "All Bedrock spend per UTC day (OPS-010), in US dollars. Modules get it as local.bedrock_caps_usd; the budget package counts micro-USD (JDM-I04)."
  type        = number
  default     = 1.50
  validation {
    condition     = var.cost_cap_platform_per_day >= 0 && var.cost_cap_platform_per_day * 1000000 == floor(var.cost_cap_platform_per_day * 1000000)
    error_message = "A cap is nonnegative US dollars, in whole micro-USD (at most 6 decimal places)."
  }
}

# --- Bedrock models (OPS-006). Chosen when model access is turned on (OPS-T11 criterion 8). ---
variable "bedrock_model_parser_leftovers" {
  description = "Amazon Nova Micro, the cheapest model with Converse tool forcing (OPS-T11, 2026-12-03): $0.035 / $0.14 per million tokens."
  type        = string
  default     = "us.amazon.nova-micro-v1:0"
}
variable "bedrock_model_matcher" {
  type    = string
  default = null
}

# --- Sign-in, the API, and CloudFront (web-app-and-api: WEB-004, WEB-010, OPS-015, OPS-014) ---
variable "hosted_ui_domain_prefix" {
  type    = string
  default = "froop-dev-sign-in"
}
variable "self_sign_up_enabled" {
  type    = bool
  default = false
}
variable "allow_localhost_urls" {
  type    = bool
  default = true
}
variable "callback_urls" {
  type    = list(string)
  default = ["http://localhost:5173/"]
}
variable "sign_out_urls" {
  type    = list(string)
  default = ["http://localhost:5173/"]
}
variable "dashboard_origins" {
  description = "Origins the browser calls the API and posts uploads from: the dashboard's address, plus localhost in dev."
  type        = list(string)
  default     = ["http://localhost:5173"]
}
variable "api_throttle_rate" {
  type    = number
  default = 10
}
variable "api_throttle_burst" {
  type    = number
  default = 20
}
variable "signing_public_key_path" {
  description = "The CloudFront signing key's public half, committed after it's made by hand (OPS-014)."
  type        = string
  default     = "signing_public_key.pem"
}

# --- Discovery (JDM-T12) ---
variable "schedule_enabled" {
  type    = bool
  default = false
}

# --- Email and the parser (OPS-015, EB-024, EB-025), for the resumes module ---
variable "ses_sender_address" {
  type    = string
  default = null
}
variable "parser" {
  type = object({
    timeout_seconds         = number
    memory_mb               = number
    max_retry_attempts      = number
    time_limit_seconds      = number
    pending_timeout_seconds = number
    max_leftover_sections   = number
    max_section_chars       = number
    max_output_tokens       = number
    bedrock_timeout_seconds = number
  })
  default = {
    timeout_seconds         = 120, memory_mb = 512, max_retry_attempts = 1, time_limit_seconds = 10,
    pending_timeout_seconds = 600, max_leftover_sections = 3, max_section_chars = 6000,
    max_output_tokens       = 1500, bedrock_timeout_seconds = 20
  }
}

variable "discovery_lease_seconds" {
  description = "Lifetime of the Jobicy worker lease in seconds."
  type        = number
  default     = 180
}

variable "discovery_interval_seconds" {
  description = "Minimum UTC polling bucket width in seconds. The scheduler still ticks hourly."
  type        = number
  default     = 3600
}
