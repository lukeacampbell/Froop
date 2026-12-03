# OPS-T04: the shared table and the three buckets (OPS-I02). Every value is a setting (OPS-I01).

variable "name_prefix" {
  type    = string
  default = "froop-dev"
  validation {
    condition     = can(regex("^froop-[a-z0-9-]{1,25}$", var.name_prefix))
    error_message = "Use a short froop- prefixed resource name."
  }
}

variable "table_name" {
  description = "The shared table's name. Defaults to name_prefix."
  type        = string
  default     = null
}

variable "table_deletion_protection" {
  description = "OPS-015: on, so an apply can't delete the only environment's data. Turning it off is a deliberate change."
  type        = bool
  default     = true
}

variable "table_point_in_time_recovery" {
  description = "Continuous backups. Off by default to stay in the free tier (OPS-009)."
  type        = bool
  default     = false
}

variable "upload_cors_origins" {
  description = "Origins a browser may POST uploads from: the dashboard's address, plus localhost in dev (EB-018, WEB-010)."
  type        = list(string)
  default     = []
  validation {
    condition     = alltrue([for o in var.upload_cors_origins : can(regex("^https://[^/*]+$", o)) || can(regex("^http://localhost(:[0-9]+)?$", o))])
    error_message = "Each origin is https://host (no path or wildcard), or http://localhost in dev."
  }
}

variable "resumes_infrequent_access_after_days" {
  description = "OPS-I02 allows moving resumes to Standard-IA after 30 days. Null keeps them in Standard. Resumes never expire (DEL-007)."
  type        = number
  default     = null
}
