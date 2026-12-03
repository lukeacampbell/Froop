variable "name_prefix" {
  description = "Prefix for every resource name in this module."
  type        = string
  default     = "froop-dev"
  validation {
    condition     = can(regex("^froop-[a-z0-9-]{1,25}$", var.name_prefix))
    error_message = "Use a short froop- prefixed resource name."
  }
}

variable "hosted_ui_domain_prefix" {
  description = "Prefix of the hosted UI's address (<prefix>.auth.<region>.amazoncognito.com). Must be unique in the region."
  type        = string
  validation {
    condition     = can(regex("^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$", var.hosted_ui_domain_prefix)) && !strcontains(var.hosted_ui_domain_prefix, "cognito") && !strcontains(var.hosted_ui_domain_prefix, "aws")
    error_message = "Use lowercase letters, digits, and hyphens. Cognito rejects prefixes containing \"cognito\" or \"aws\"."
  }
}

variable "self_sign_up_enabled" {
  description = "Whether students can create their own accounts (WEB-004). Off by default: an administrator creates accounts."
  type        = bool
  default     = false
}

variable "allow_localhost_urls" {
  description = "Whether callback and sign-out URLs may point at localhost. On for dev only (WEB-T02 criterion 4)."
  type        = bool
  default     = false
}

variable "callback_urls" {
  description = "Where the hosted UI may send a student after sign-in: the dashboard's address, plus localhost in dev."
  type        = list(string)
  validation {
    condition     = length(var.callback_urls) > 0
    error_message = "Give at least one callback URL."
  }
  validation {
    condition     = alltrue([for url in var.callback_urls : can(regex("^https://[^/]+", url)) || can(regex("^http://localhost(:[0-9]+)?(/|$)", url))])
    error_message = "Callback URLs must use https, except http://localhost."
  }
  validation {
    condition     = var.allow_localhost_urls || alltrue([for url in var.callback_urls : !can(regex("^https?://localhost(:[0-9]+)?(/|$)", url))])
    error_message = "Localhost callback URLs are allowed only when allow_localhost_urls is true."
  }
}

variable "sign_out_urls" {
  description = "Where the hosted UI may send a student after sign-out."
  type        = list(string)
  validation {
    condition     = length(var.sign_out_urls) > 0
    error_message = "Give at least one sign-out URL."
  }
  validation {
    condition     = alltrue([for url in var.sign_out_urls : can(regex("^https://[^/]+", url)) || can(regex("^http://localhost(:[0-9]+)?(/|$)", url))])
    error_message = "Sign-out URLs must use https, except http://localhost."
  }
  validation {
    condition     = var.allow_localhost_urls || alltrue([for url in var.sign_out_urls : !can(regex("^https?://localhost(:[0-9]+)?(/|$)", url))])
    error_message = "Localhost sign-out URLs are allowed only when allow_localhost_urls is true."
  }
}

variable "deletion_protection" {
  description = "Stops the user pool, and every account in it, from being deleted by an apply."
  type        = bool
  default     = true
}
