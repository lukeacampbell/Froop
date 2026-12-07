variable "aws_account_id" {
  type = string
  validation {
    condition     = can(regex("^[0-9]{12}$", var.aws_account_id))
    error_message = "Supply the 12-digit account ID."
  }
}

variable "aws_region" {
  description = "Criterion 3: everything is in us-east-1."
  type        = string
  default     = "us-east-1"
  validation {
    condition     = var.aws_region == "us-east-1"
    error_message = "OPS-T02 criterion 3: everything is in us-east-1."
  }
}

variable "github_repository" {
  type    = string
  default = "lukeacampbell/Froop"
}

variable "github_repository_immutable" {
  description = "The repository's immutable OIDC subject prefix (owner@ownerId/repo@repoId). This repository has GitHub's immutable subject claims turned on, so tokens carry this form; null trusts only the name form."
  type        = string
  default     = "lukeacampbell@174220044/Froop@1445053829"
}

variable "deploy_environment" {
  description = "The GitHub environment deploys run in (main only, with an account-owner reviewer; see infra/README.md)."
  type        = string
  default     = "froop-dev"
}

variable "create_github_oidc_provider" {
  description = "The account already has a provider for token.actions.githubusercontent.com (criterion 1), so it's read, not created. Set true only in an account without one."
  type        = bool
  default     = false
}

variable "ecr_repositories" {
  description = "OPS-004: one repository per Lambda function."
  type        = list(string)
  default     = ["api", "scraper", "renderer", "parser", "matcher", "notifier", "dispatcher"]
}

variable "ecr_keep_images_default" {
  description = "OPS-004: keep the last 10 images in each repository."
  type        = number
  default     = 10
}

variable "ecr_keep_images" {
  description = "Per-repository overrides, for example { renderer = 3 } once OPS-015 is Accepted."
  type        = map(number)
  default     = {}
}
