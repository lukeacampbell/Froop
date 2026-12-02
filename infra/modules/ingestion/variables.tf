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
