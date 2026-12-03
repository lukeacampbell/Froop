# OPS-T07 criterion 1: the reusable role pattern. One role per Lambda function, its own
# log group, the permissions boundary, and only the statements the caller lists, each
# naming its resources (scripts/check_iam.py fails CI on data access to "*").
#
#   module "matcher_role" {
#     source                   = "../lambda_role"
#     function_name            = "${var.name_prefix}-matcher"
#     permissions_boundary_arn = var.permissions_boundary_arn
#     statements = [{ Effect = "Allow", Action = ["dynamodb:GetItem"], Resource = var.table_arn }]
#   }

variable "function_name" {
  type = string
  validation {
    condition     = can(regex("^froop-[a-z0-9-]{1,50}$", var.function_name))
    error_message = "Role and function names start with froop- (OPS-T11: the deploy role only creates froop-* roles)."
  }
}

variable "permissions_boundary_arn" {
  type    = string
  default = null
}

variable "log_retention_days" {
  description = "OPS-015: 14 days."
  type        = number
  default     = 14
}

variable "statements" {
  description = "IAM policy statements for this function only, each with its own Resource ARNs."
  type        = any
  default     = []
}

variable "trusted_services" {
  description = "Who may assume the role: Lambda by default."
  type        = list(string)
  default     = ["lambda.amazonaws.com"]
}

resource "aws_cloudwatch_log_group" "this" {
  name              = "/aws/lambda/${var.function_name}"
  retention_in_days = var.log_retention_days
}

resource "aws_iam_role" "this" {
  name                 = var.function_name
  permissions_boundary = var.permissions_boundary_arn
  assume_role_policy = jsonencode({ Version = "2012-10-17", Statement = [{
    Effect = "Allow", Principal = { Service = var.trusted_services }, Action = "sts:AssumeRole"
  }] })
}

resource "aws_iam_role_policy" "this" {
  role = aws_iam_role.this.id
  name = var.function_name
  policy = jsonencode({ Version = "2012-10-17", Statement = concat([
    { Effect = "Allow", Action = ["logs:CreateLogStream", "logs:PutLogEvents"], Resource = "${aws_cloudwatch_log_group.this.arn}:*" }
  ], var.statements) })
}

output "role_arn" { value = aws_iam_role.this.arn }
output "role_name" { value = aws_iam_role.this.name }
output "log_group_name" { value = aws_cloudwatch_log_group.this.name }
output "log_group_arn" { value = aws_cloudwatch_log_group.this.arn }
