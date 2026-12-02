terraform {
  required_version = ">= 1.10, < 2.0"
  backend "s3" {}
  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = "~> 6.0"
    }
  }
}
variable "aws_region" {
  type    = string
  default = "us-east-1"
}
variable "aws_account_id" {
  type = string
  validation {
    condition     = can(regex("^[0-9]{12}$", var.aws_account_id))
    error_message = "Supply the account owner's 12-digit AWS account ID."
  }
}
variable "table_name" { type = string }
variable "image_uri" { type = string }
variable "alarm_topic_arn" { type = string }
variable "permissions_boundary_arn" {
  type    = string
  default = null
}
variable "schedule_enabled" {
  type    = bool
  default = false
}

provider "aws" {
  region              = var.aws_region
  allowed_account_ids = [var.aws_account_id]
  default_tags { tags = { Project = "Froop", Environment = "dev", Component = "discovery" } }
}

data "aws_dynamodb_table" "shared" { name = var.table_name }

module "ingestion" {
  source                   = "../../modules/ingestion"
  table_name               = data.aws_dynamodb_table.shared.name
  table_arn                = data.aws_dynamodb_table.shared.arn
  image_uri                = var.image_uri
  alarm_topic_arn          = var.alarm_topic_arn
  permissions_boundary_arn = var.permissions_boundary_arn
  schedule_enabled         = var.schedule_enabled
}
output "discovery_queue_url" { value = module.ingestion.queue_url }
output "discovery_function_name" { value = module.ingestion.function_name }
output "discovery_dead_letter_queue_url" { value = module.ingestion.dead_letter_queue_url }
