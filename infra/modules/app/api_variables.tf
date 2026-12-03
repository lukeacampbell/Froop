# WEB-T03: settings for the API. Every value comes from the environment's tfvars or
# from another module's outputs (OPS-I01).

variable "api_image_uri" {
  description = "The `api` container image, by digest (OPS-004, OPS-T05)."
  type        = string
  validation {
    condition     = can(regex("@sha256:[a-f0-9]{64}$", var.api_image_uri))
    error_message = "Supply an immutable ECR image digest, not a mutable tag."
  }
}

variable "api_timeout_seconds" {
  description = "The API Lambda's timeout. It must stay under API Gateway's 30 seconds (WEB-011)."
  type        = number
  default     = 10
  validation {
    condition     = var.api_timeout_seconds >= 1 && var.api_timeout_seconds < 30
    error_message = "The API's timeout must be at least 1 second and under 30."
  }
}

variable "api_memory_mb" {
  description = "The API Lambda's memory."
  type        = number
  default     = 512
}

variable "cors_allowed_origins" {
  description = "The origins a browser may call the API from: the dashboard's address, plus localhost in dev (WEB-010)."
  type        = list(string)
  validation {
    condition     = length(var.cors_allowed_origins) > 0 && !contains(var.cors_allowed_origins, "*")
    error_message = "List the dashboard's origins. A wildcard isn't allowed."
  }
  validation {
    condition     = alltrue([for origin in var.cors_allowed_origins : can(regex("^https://[^/]+$", origin)) || can(regex("^http://localhost(:[0-9]+)?$", origin))])
    error_message = "An origin is a scheme and host with no path, using https except for http://localhost."
  }
  validation {
    condition     = var.allow_localhost_urls || alltrue([for origin in var.cors_allowed_origins : !can(regex("^https?://localhost(:[0-9]+)?$", origin))])
    error_message = "Localhost origins are allowed only when allow_localhost_urls is true."
  }
}

variable "api_throttle_rate" {
  description = "Steady requests per second for the whole API (OPS-015)."
  type        = number
  default     = 10
}

variable "api_throttle_burst" {
  description = "Burst limit for the whole API (OPS-015)."
  type        = number
  default     = 20
}

variable "table_name" {
  description = "The shared DynamoDB table's name (OPS-I02)."
  type        = string
}

variable "table_arn" {
  description = "The shared DynamoDB table's ARN."
  type        = string
}

variable "uploads_bucket_name" {
  description = "The uploads bucket's name (OPS-I02)."
  type        = string
}

variable "uploads_bucket_arn" {
  description = "The uploads bucket's ARN."
  type        = string
}

variable "resumes_bucket_arn" {
  description = "The resumes bucket's ARN (OPS-I02)."
  type        = string
}

variable "resumes_bucket_name" {
  description = "The resumes bucket's name."
  type        = string
}

variable "signing_key_secret_arn" {
  description = "The Secrets Manager secret that holds the CloudFront signing key (OPS-I03, OPS-014)."
  type        = string
}

variable "match_queue_arn" {
  description = "The match queue's ARN, for regeneration work (JDM-I05, WEB-013). Null until that queue exists."
  type        = string
  default     = null
}

variable "match_queue_url" {
  description = "The match queue's URL. Set it together with match_queue_arn."
  type        = string
  default     = null
}

variable "alarm_topic_arn" {
  description = "The team's SNS alarm topic (OPS-I04)."
  type        = string
}

variable "api_latency_alarm_ms" {
  description = "The API's p95 latency, in milliseconds, above which the latency alarm fires."
  type        = number
  default     = 3000
}

variable "log_retention_days" {
  description = "How long the API Lambda's logs are kept (OPS-015)."
  type        = number
  default     = 14
}

variable "permissions_boundary_arn" {
  description = "An IAM permissions boundary for the API's role, if the account uses one."
  type        = string
  default     = null
}
