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
  description = "CloudWatch retention for scraper logs (OPS-015)."
  type        = number
  default     = 14
}
