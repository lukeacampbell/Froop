variable "name_prefix" {
  type    = string
  default = "froop-dev"
  validation {
    condition     = can(regex("^froop-[a-z0-9-]{1,25}$", var.name_prefix))
    error_message = "Use a short froop- prefixed resource name."
  }
}
variable "table_name" { type = string }
variable "table_arn" { type = string }
variable "image_uri" {
  type = string
  validation {
    condition     = can(regex("@sha256:[a-f0-9]{64}$", var.image_uri))
    error_message = "Supply an immutable ECR image digest, not a mutable tag."
  }
}
variable "permissions_boundary_arn" {
  type    = string
  default = null
}
variable "alarm_topic_arn" { type = string }
variable "schedule_enabled" {
  type    = bool
  default = false
}
variable "max_pages" {
  type    = number
  default = 10
  validation {
    condition     = var.max_pages >= 1 && var.max_pages <= 20 && floor(var.max_pages) == var.max_pages
    error_message = "max_pages must be an integer from 1 to 20."
  }
}

variable "discovery_lease_seconds" {
  description = "Lifetime of the Jobicy worker lease in seconds."
  type        = number
  default     = 180
  validation {
    condition     = var.discovery_lease_seconds >= 180 && var.discovery_lease_seconds == floor(var.discovery_lease_seconds)
    error_message = "discovery_lease_seconds must be a whole number of at least 180 seconds."
  }
}

variable "discovery_interval_seconds" {
  description = "Minimum UTC polling bucket width in seconds. The scheduler still ticks hourly."
  type        = number
  default     = 3600
  validation {
    condition     = var.discovery_interval_seconds >= 3600 && var.discovery_interval_seconds == floor(var.discovery_interval_seconds)
    error_message = "discovery_interval_seconds must be a whole number of at least 3600 seconds."
  }
}

variable "log_retention_days" {
  description = "CloudWatch retention for scraper and Matcher logs (OPS-015)."
  type        = number
  default     = 14
}

variable "renderer_timeout_seconds" {
  description = "Timeout of the delivery Renderer Lambda; render queue visibility is at least 6x this (OPS-Q14)."
  type        = number
  default     = 160
  validation {
    condition     = var.renderer_timeout_seconds >= 10 && floor(var.renderer_timeout_seconds) == var.renderer_timeout_seconds
    error_message = "renderer_timeout_seconds must be a whole number of at least 10 seconds."
  }
}

variable "matcher_image_uri" {
  description = "Immutable ECR image digest for the Matcher Lambda. Leave null until built."
  type        = string
  default     = null
  validation {
    condition     = var.matcher_image_uri == null || can(regex("@sha256:[a-f0-9]{64}$", var.matcher_image_uri))
    error_message = "Supply an immutable ECR image digest for matcher_image_uri, not a mutable tag."
  }
}

variable "bedrock_model_matcher" {
  description = "Configured Bedrock model or inference profile ID for the Matcher."
  type        = string
  default     = "us.amazon.nova-micro-v1:0"
  validation {
    condition     = length(trimspace(var.bedrock_model_matcher)) > 0
    error_message = "bedrock_model_matcher must not be empty."
  }
}

variable "bedrock_pricing_version" {
  type    = string
  default = ""
}

variable "bedrock_pricing" {
  type = object({
    version = string
    regions = map(map(object({
      input_per_1000  = number
      output_per_1000 = number
    })))
  })
  default = { version = "", regions = {} }
}

variable "bedrock_caps_usd" {
  type = object({
    user_hour     = number
    platform_hour = number
    platform_day  = number
  })
  default = { user_hour = 1, platform_hour = 5, platform_day = 1.50 }
  validation {
    condition = alltrue([
      for v in [var.bedrock_caps_usd.user_hour, var.bedrock_caps_usd.platform_hour, var.bedrock_caps_usd.platform_day] :
      v >= 0 && floor(v * 1000000) == v * 1000000
    ])
    error_message = "Bedrock cost caps must be nonnegative whole micro-USD amounts."
  }
}

variable "matcher_lease_seconds" {
  type    = number
  default = 180
  validation {
    condition     = var.matcher_lease_seconds >= 180 && floor(var.matcher_lease_seconds) == var.matcher_lease_seconds
    error_message = "matcher_lease_seconds must be a whole number of at least 180 seconds."
  }
}

variable "matcher_max_attempts" {
  type    = number
  default = 2
  validation {
    condition     = var.matcher_max_attempts >= 1 && var.matcher_max_attempts <= 10 && floor(var.matcher_max_attempts) == var.matcher_max_attempts
    error_message = "matcher_max_attempts must be a whole number from 1 to 10."
  }
}

variable "matcher_max_input_tokens" {
  description = "Maximum Matcher input bound (UTF-8 JSON bytes plus overhead when CountTokens falls back)."
  type        = number
  default     = 48000
  validation {
    condition     = var.matcher_max_input_tokens >= 1 && floor(var.matcher_max_input_tokens) == var.matcher_max_input_tokens
    error_message = "matcher_max_input_tokens must be a positive integer."
  }
}

variable "matcher_max_output_tokens" {
  description = "Maximum Bedrock output tokens for Matcher structured ranking."
  type        = number
  default     = 4096
  validation {
    condition     = var.matcher_max_output_tokens >= 1 && floor(var.matcher_max_output_tokens) == var.matcher_max_output_tokens
    error_message = "matcher_max_output_tokens must be a positive integer."
  }
}

variable "matcher_bedrock_timeout_seconds" {
  type    = number
  default = 30
  validation {
    condition     = var.matcher_bedrock_timeout_seconds >= 1 && var.matcher_bedrock_timeout_seconds <= 60 && floor(var.matcher_bedrock_timeout_seconds) == var.matcher_bedrock_timeout_seconds
    error_message = "matcher_bedrock_timeout_seconds must be a whole number from 1 to 60."
  }
}

variable "matcher_ranker" {
  description = "Matcher ranking backend: bedrock (default) or lexical fallback when Bedrock quota is unavailable (JDM-017)."
  type        = string
  default     = "bedrock"
  validation {
    condition     = contains(["bedrock", "lexical"], var.matcher_ranker)
    error_message = "matcher_ranker must be \"bedrock\" or \"lexical\"."
  }
}

variable "matcher_recovery_lease_seconds" {
  type    = number
  default = 180
  validation {
    condition     = var.matcher_recovery_lease_seconds >= 180 && floor(var.matcher_recovery_lease_seconds) == var.matcher_recovery_lease_seconds
    error_message = "matcher_recovery_lease_seconds must be a whole number of at least 180 seconds."
  }
}

variable "matcher_recovery_page_size" {
  type    = number
  default = 100
  validation {
    condition     = var.matcher_recovery_page_size >= 1 && var.matcher_recovery_page_size <= 100 && floor(var.matcher_recovery_page_size) == var.matcher_recovery_page_size
    error_message = "matcher_recovery_page_size must be a whole number from 1 to 100."
  }
}

variable "matcher_recovery_max_pages" {
  type    = number
  default = 10
  validation {
    condition     = var.matcher_recovery_max_pages >= 1 && floor(var.matcher_recovery_max_pages) == var.matcher_recovery_max_pages
    error_message = "matcher_recovery_max_pages must be a whole number of at least 1."
  }
}

variable "matcher_recovery_reserve_ms" {
  type    = number
  default = 15000
  validation {
    condition     = var.matcher_recovery_reserve_ms >= 15000 && floor(var.matcher_recovery_reserve_ms) == var.matcher_recovery_reserve_ms
    error_message = "matcher_recovery_reserve_ms must be a whole number of at least 15000."
  }
}
