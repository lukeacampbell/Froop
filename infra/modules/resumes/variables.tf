# DEL-T07: delivery's part of the resumes module. Everything another area owns
# arrives here as an input (OPS-I01 to OPS-I03, JDM-I03): the table, the resumes
# bucket, the render queue and its DLQ, the signing key, and the SES sender.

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
variable "resumes_bucket_name" { type = string }
variable "resumes_bucket_arn" { type = string }

variable "renderer_image_uri" {
  type = string
  validation {
    condition     = can(regex("@sha256:[a-f0-9]{64}$", var.renderer_image_uri))
    error_message = "Supply an immutable ECR image digest, not a mutable tag."
  }
}

variable "notifier_image_uri" {
  type = string
  validation {
    condition     = can(regex("@sha256:[a-f0-9]{64}$", var.notifier_image_uri))
    error_message = "Supply an immutable ECR image digest, not a mutable tag."
  }
}

# The render queue and its DLQ are job-discovery-and-matching's (JDM-T10); delivery owns the consumer.
variable "render_queue_arn" { type = string }
variable "render_dead_letter_queue_name" { type = string }

# The render queue's visibility timeout, from the same module that creates the queue (JDM-T10).
# The Renderer's event source mapping checks it is at least six times the Renderer's timeout.
variable "render_queue_visibility_timeout_seconds" { type = number }

variable "ses_sender_address" {
  type = string
  validation {
    condition     = can(regex("^[^@\\s]+@[^@\\s]+$", var.ses_sender_address))
    error_message = "Supply the one verified SES sender address (OPS-008)."
  }
}

variable "signing_key_secret_arn" { type = string }
variable "cloudfront_key_pair_id" { type = string }
variable "resume_link_domain" { type = string }

variable "alarm_topic_arn" { type = string }

variable "log_retention_days" {
  description = "How long the parser's, Renderer's, and Notifier's logs are kept (OPS-015)."
  type        = number
  default     = 14
}

variable "permissions_boundary_arn" {
  type    = string
  default = null
}

# Digests send real email, so a new environment starts with the schedules off.
variable "schedules_enabled" {
  type    = bool
  default = false
}

variable "digest_link_ttl_seconds" {
  type    = number
  default = 604800 # 7 days (DEL-004, DEL-T06)
  validation {
    condition     = var.digest_link_ttl_seconds >= 3600 && var.digest_link_ttl_seconds <= 604800
    error_message = "Digest links last from 1 hour to 7 days."
  }
}

variable "render_compile_timeout_seconds" {
  type    = number
  default = 20 # DEL-T02
}

variable "fit" {
  description = "DEL-T03 fitting settings, calibrated 2026-12-02."
  type = object({
    decay          = number
    line_budget    = number
    chars_per_line = number
    max_attempts   = number
  })
  default = { decay = 0.85, line_budget = 56, chars_per_line = 95, max_attempts = 5 }
  validation {
    condition     = var.fit.max_attempts >= 1 && var.fit.max_attempts <= 5
    error_message = "DEL-T03 allows at most 5 render attempts."
  }
}

variable "render_max_concurrency" {
  type    = number
  default = 2
  validation {
    condition     = var.render_max_concurrency >= 2 && var.render_max_concurrency <= 10
    error_message = "SQS event-source concurrency is 2 to 10 here."
  }
}
