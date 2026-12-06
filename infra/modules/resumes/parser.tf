# EB-T07: the Bank parser Lambda, its S3 trigger, its DLQ, and its alarms.
# Shared inputs (name_prefix, the table, the alarm topic, the permissions boundary)
# are declared in variables.tf; the account and region come from delivery.tf's data sources.

variable "uploads_bucket_name" { type = string }
variable "uploads_bucket_arn" { type = string }

variable "parser_image_uri" {
  type = string
  validation {
    condition     = can(regex("@sha256:[a-f0-9]{64}$", var.parser_image_uri))
    error_message = "Supply an immutable ECR image digest, not a mutable tag."
  }
}

variable "bedrock_model_parser_leftovers" {
  description = "The Bedrock model or inference profile ID for leftover sections (OPS-006, EB-024)."
  type        = string
}

variable "bedrock_pricing" {
  description = "Verified micro-USD per 1000 tokens, keyed by AWS region then exact model ID. Empty disables model calls."
  type = object({
    version = string
    regions = map(map(object({ input_per_1000 = number, output_per_1000 = number })))
  })
  default = { version = "", regions = {} }
  validation {
    condition = (length(var.bedrock_pricing.regions) == 0 || trimspace(var.bedrock_pricing.version) != "") && alltrue(flatten([
      for models in values(var.bedrock_pricing.regions) : [
        for price in values(models) : alltrue([
          for n in [price.input_per_1000, price.output_per_1000] : n > 0 && n == floor(n)
        ])
      ]
    ]))
    error_message = "Supply a version and positive whole micro-USD rates for each configured model."
  }
}

variable "bedrock_pricing_version" {
  description = "Expected rate-table release, pinned independently of the supplied BEDROCK_PRICING JSON."
  type        = string
  default     = ""
}

variable "bedrock_caps_usd" {
  description = "OPS-002 and OPS-010 limits in USD, matching the dev root."
  type        = object({ user_hour = number, platform_hour = number, platform_day = number })
  default     = { user_hour = 1, platform_hour = 5, platform_day = 1.50 }
  validation {
    condition     = alltrue([for n in values(var.bedrock_caps_usd) : n >= 0 && n * 1000000 == floor(n * 1000000)])
    error_message = "Spend caps must be nonnegative USD representable in whole micro-USD."
  }
}

variable "parser" {
  description = "EB-024 and EB-025 settings."
  type = object({
    timeout_seconds         = number
    memory_mb               = number
    max_retry_attempts      = number
    time_limit_seconds      = number
    pending_timeout_seconds = number
    max_leftover_sections   = number
    max_section_chars       = number
    max_output_tokens       = number
    bedrock_timeout_seconds = number
    request_overhead_tokens = number
  })
  default = {
    timeout_seconds         = 120 # EB-025
    memory_mb               = 512
    max_retry_attempts      = 1
    time_limit_seconds      = 10  # EB-T03
    pending_timeout_seconds = 600 # EB-021
    max_leftover_sections   = 3   # EB-024
    max_section_chars       = 6000
    max_output_tokens       = 1500
    bedrock_timeout_seconds = 20
    request_overhead_tokens = 1000 # EB-024 amendment A
  }
  validation {
    condition     = var.parser.max_retry_attempts >= 0 && var.parser.max_retry_attempts <= 2
    error_message = "Lambda allows 0 to 2 asynchronous retries."
  }
  validation {
    condition     = var.parser.timeout_seconds >= var.parser.time_limit_seconds + var.parser.max_leftover_sections * var.parser.bedrock_timeout_seconds + 10
    error_message = "The timeout must cover parsing plus every Bedrock call (EB-025)."
  }
}

locals {
  parser = "${var.name_prefix}-parser"
  # A cross-region inference profile (us.anthropic...) also needs its foundation model.
  parser_model_base = replace(var.bedrock_model_parser_leftovers, "/^(us|eu|apac|global|us-gov|ca|jp|au)\\./", "")
  parser_model_arns = distinct(concat(
    ["arn:aws:bedrock:*::foundation-model/${local.parser_model_base}"],
    local.parser_model_base == var.bedrock_model_parser_leftovers ? [] :
    ["arn:aws:bedrock:${local.region}:${local.account}:inference-profile/${var.bedrock_model_parser_leftovers}"]
  ))
}

resource "aws_cloudwatch_log_group" "parser" {
  name              = "/aws/lambda/${local.parser}"
  retention_in_days = var.log_retention_days
}

resource "aws_sqs_queue" "parser_dead_letter" {
  name                      = "${local.parser}-dlq"
  message_retention_seconds = 1209600
  sqs_managed_sse_enabled   = true
}

resource "aws_iam_role" "parser" {
  name                 = local.parser
  permissions_boundary = var.permissions_boundary_arn
  assume_role_policy   = local.lambda_trust
}

# Criterion 3: read uploads/, write DOC# items, call the configured model, and use
# the cost reservation records (JDM-I04). Plus logs and its own DLQ.
resource "aws_iam_role_policy" "parser" {
  role = aws_iam_role.parser.id
  policy = jsonencode({ Version = "2012-10-17", Statement = [
    { Effect = "Allow", Action = ["logs:CreateLogStream", "logs:PutLogEvents"], Resource = "${aws_cloudwatch_log_group.parser.arn}:*" },
    { Effect = "Allow", Action = ["s3:GetObject"], Resource = "${var.uploads_bucket_arn}/uploads/*" },
    { Effect   = "Allow", Action = ["dynamodb:GetItem", "dynamodb:Query", "dynamodb:PutItem", "dynamodb:UpdateItem", "dynamodb:DeleteItem", "dynamodb:BatchWriteItem", "dynamodb:ConditionCheckItem"],
      Resource = var.table_arn,
    Condition = { "ForAllValues:StringLike" = { "dynamodb:LeadingKeys" = ["USER#*", "COST#*"] } } },
    { Effect = "Allow", Action = ["bedrock:InvokeModel"], Resource = local.parser_model_arns },
    { Effect = "Allow", Action = ["sqs:SendMessage"], Resource = aws_sqs_queue.parser_dead_letter.arn },
  ] })
}

resource "aws_lambda_function" "parser" {
  function_name = local.parser
  role          = aws_iam_role.parser.arn
  package_type  = "Image"
  image_uri     = var.parser_image_uri
  architectures = ["x86_64"]
  timeout       = var.parser.timeout_seconds
  memory_size   = var.parser.memory_mb
  environment {
    variables = {
      BEDROCK_PRICING_VERSION        = var.bedrock_pricing_version
      BEDROCK_PRICING                = jsonencode(var.bedrock_pricing)
      COST_CAP_USER_PER_HOUR         = tostring(var.bedrock_caps_usd.user_hour * 1000000)
      COST_CAP_PLATFORM_PER_HOUR     = tostring(var.bedrock_caps_usd.platform_hour * 1000000)
      COST_CAP_PLATFORM_PER_DAY      = tostring(var.bedrock_caps_usd.platform_day * 1000000)
      TABLE_NAME                     = var.table_name
      UPLOADS_BUCKET                 = var.uploads_bucket_name
      BEDROCK_MODEL_PARSER_LEFTOVERS = var.bedrock_model_parser_leftovers
      PARSER_TIME_LIMIT_SECONDS      = tostring(var.parser.time_limit_seconds)
      UPLOAD_PENDING_TIMEOUT_SECONDS = tostring(var.parser.pending_timeout_seconds)
      UPLOAD_CLAIM_SECONDS           = tostring(var.parser.timeout_seconds) # a claim lasts one run (EB-T05)
      PARSER_MAX_LEFTOVER_SECTIONS   = tostring(var.parser.max_leftover_sections)
      PARSER_MAX_SECTION_CHARS       = tostring(var.parser.max_section_chars)
      PARSER_MAX_OUTPUT_TOKENS       = tostring(var.parser.max_output_tokens)
      PARSER_REQUEST_OVERHEAD_TOKENS = tostring(var.parser.request_overhead_tokens)
      PARSER_BEDROCK_TIMEOUT_SECONDS = tostring(var.parser.bedrock_timeout_seconds)
    }
  }
  depends_on = [aws_iam_role_policy.parser, aws_cloudwatch_log_group.parser]
}

# Criterion 6: one retry (EB-025), then the DLQ (EB-021).
resource "aws_lambda_function_event_invoke_config" "parser" {
  function_name                = aws_lambda_function.parser.function_name
  maximum_retry_attempts       = var.parser.max_retry_attempts
  maximum_event_age_in_seconds = 3600
  destination_config {
    on_failure { destination = aws_sqs_queue.parser_dead_letter.arn }
  }
}

# Criterion 2: an object created under uploads/ starts the parser. The uploads bucket
# is build-and-operation's (OPS-T04); this is its only notification (OPS-I02).
resource "aws_lambda_permission" "uploads" {
  statement_id   = "AllowUploadsBucket"
  action         = "lambda:InvokeFunction"
  function_name  = aws_lambda_function.parser.function_name
  principal      = "s3.amazonaws.com"
  source_arn     = var.uploads_bucket_arn
  source_account = local.account
}

resource "aws_s3_bucket_notification" "uploads" {
  bucket = var.uploads_bucket_name
  lambda_function {
    lambda_function_arn = aws_lambda_function.parser.arn
    events              = ["s3:ObjectCreated:*"]
    filter_prefix       = "uploads/"
    filter_suffix       = ".tex"
  }
  depends_on = [aws_lambda_permission.uploads]
}

resource "aws_cloudwatch_metric_alarm" "parser_dlq" {
  alarm_name          = "${local.parser}-dlq"
  namespace           = "AWS/SQS"
  metric_name         = "ApproximateNumberOfMessagesVisible"
  dimensions          = { QueueName = aws_sqs_queue.parser_dead_letter.name }
  statistic           = "Maximum"
  period              = 300
  evaluation_periods  = 1
  threshold           = 0
  comparison_operator = "GreaterThanThreshold"
  treat_missing_data  = "notBreaching"
  alarm_actions       = [var.alarm_topic_arn]
}

resource "aws_cloudwatch_metric_alarm" "parser_errors" {
  alarm_name          = "${local.parser}-errors"
  namespace           = "AWS/Lambda"
  metric_name         = "Errors"
  dimensions          = { FunctionName = aws_lambda_function.parser.function_name }
  statistic           = "Sum"
  period              = 300
  evaluation_periods  = 1
  threshold           = 0
  comparison_operator = "GreaterThanThreshold"
  treat_missing_data  = "notBreaching"
  alarm_actions       = [var.alarm_topic_arn]
}

output "parser_function_name" { value = aws_lambda_function.parser.function_name }
output "parser_dead_letter_queue_url" { value = aws_sqs_queue.parser_dead_letter.url }
