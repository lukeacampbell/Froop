# DEL-T07: the Renderer, the Notifier, the render-queue consumer, the digest
# schedules, and their alarms. The parser (EB-T07) gets its own file here.

data "aws_caller_identity" "current" {}
data "aws_region" "current" {}

locals {
  account      = data.aws_caller_identity.current.account_id
  region       = data.aws_region.current.region
  renderer     = "${var.name_prefix}-renderer"
  notifier     = "${var.name_prefix}-notifier"
  schedules    = { for s in jsondecode(file("${path.module}/digest_schedules.json")) : s.name => s }
  resume_items = "${var.resumes_bucket_arn}/resume/*"
  # Each fit attempt can take a full compile timeout, plus reads and writes (DEL-T03).
  renderer_timeout = var.fit.max_attempts * var.render_compile_timeout_seconds + 60
  lambda_trust = jsonencode({ Version = "2012-10-17", Statement = [{
    Effect = "Allow", Principal = { Service = "lambda.amazonaws.com" }, Action = "sts:AssumeRole"
  }] })
}

# --- The Renderer ---------------------------------------------------------------------

resource "aws_cloudwatch_log_group" "renderer" {
  name              = "/aws/lambda/${local.renderer}"
  retention_in_days = var.log_retention_days
}

resource "aws_iam_role" "renderer" {
  name                 = local.renderer
  permissions_boundary = var.permissions_boundary_arn
  assume_role_policy   = local.lambda_trust
}

# Criterion 3: read the bank through the package, write resume/, update the
# match's delivery fields, and invoke the Notifier (DEL-021).
resource "aws_iam_role_policy" "renderer" {
  role = aws_iam_role.renderer.id
  policy = jsonencode({ Version = "2012-10-17", Statement = [
    { Effect = "Allow", Action = ["logs:CreateLogStream", "logs:PutLogEvents"], Resource = "${aws_cloudwatch_log_group.renderer.arn}:*" },
    { Effect = "Allow", Action = ["sqs:ReceiveMessage", "sqs:DeleteMessage", "sqs:GetQueueAttributes", "sqs:ChangeMessageVisibility"], Resource = var.render_queue_arn },
    { Effect = "Allow", Action = ["dynamodb:GetItem", "dynamodb:Query", "dynamodb:UpdateItem"], Resource = var.table_arn,
    Condition = { "ForAllValues:StringLike" = { "dynamodb:LeadingKeys" = ["USER#*"] } } },
    { Effect = "Allow", Action = ["s3:GetObject", "s3:PutObject"], Resource = local.resume_items },
    # HeadObject on a missing key returns 404 only with ListBucket; without it, 403 (DEL-009's no-overwrite check).
    { Effect = "Allow", Action = ["s3:ListBucket"], Resource = var.resumes_bucket_arn,
    Condition = { StringLike = { "s3:prefix" = ["resume/*"] } } },
    { Effect = "Allow", Action = ["lambda:InvokeFunction"], Resource = aws_lambda_function.notifier.arn },
  ] })
}

resource "aws_lambda_function" "renderer" {
  function_name = local.renderer
  role          = aws_iam_role.renderer.arn
  package_type  = "Image"
  image_uri     = var.renderer_image_uri
  architectures = ["x86_64"]
  timeout       = local.renderer_timeout
  memory_size   = 1024
  environment {
    variables = {
      TABLE_NAME                     = var.table_name
      RESUMES_BUCKET                 = var.resumes_bucket_name
      NOTIFIER_FUNCTION_NAME         = aws_lambda_function.notifier.function_name
      RENDER_COMPILE_TIMEOUT_SECONDS = tostring(var.render_compile_timeout_seconds)
      FIT_DECAY                      = tostring(var.fit.decay)
      FIT_LINE_BUDGET                = tostring(var.fit.line_budget)
      FIT_CHARS_PER_LINE             = tostring(var.fit.chars_per_line)
      FIT_MAX_ATTEMPTS               = tostring(var.fit.max_attempts)
    }
  }
  depends_on = [aws_iam_role_policy.renderer, aws_cloudwatch_log_group.renderer]
}

# Criterion 2: the render queue's consumer. Failed records are reported, so SQS
# retries them and then moves them to the DLQ (DEL-T04).
resource "aws_lambda_event_source_mapping" "render" {
  event_source_arn        = var.render_queue_arn
  function_name           = aws_lambda_function.renderer.arn
  batch_size              = 1
  function_response_types = ["ReportBatchItemFailures"]
  scaling_config { maximum_concurrency = var.render_max_concurrency }

  lifecycle {
    # AWS: an SQS event source's visibility timeout should be at least six times the
    # function's timeout, or a message can reappear while its render is still running
    # (Luke Campbell's PR #27 review). The queue is JDM-T10's; this only checks it.
    precondition {
      condition     = var.render_queue_visibility_timeout_seconds >= 6 * local.renderer_timeout
      error_message = "The render queue's visibility timeout must be at least 6 times the Renderer's timeout (${local.renderer_timeout} s), so at least ${6 * local.renderer_timeout} s."
    }
  }
}

# --- The Notifier ---------------------------------------------------------------------

resource "aws_cloudwatch_log_group" "notifier" {
  name              = "/aws/lambda/${local.notifier}"
  retention_in_days = var.log_retention_days
}

resource "aws_iam_role" "notifier" {
  name                 = local.notifier
  permissions_boundary = var.permissions_boundary_arn
  assume_role_policy   = local.lambda_trust
}

# Criterion 4: query GSI2, read the Profile, read resume/, update delivery
# fields, read the signing key, and send through SES from the one sender.
resource "aws_iam_role_policy" "notifier" {
  role = aws_iam_role.notifier.id
  policy = jsonencode({ Version = "2012-10-17", Statement = [
    { Effect = "Allow", Action = ["logs:CreateLogStream", "logs:PutLogEvents"], Resource = "${aws_cloudwatch_log_group.notifier.arn}:*" },
    { Effect = "Allow", Action = ["dynamodb:GetItem", "dynamodb:UpdateItem"], Resource = var.table_arn,
    Condition = { "ForAllValues:StringLike" = { "dynamodb:LeadingKeys" = ["USER#*"] } } },
    # DEL-027: a digest run creates the student's DigestSend item in its claim transaction.
    { Sid = "ClaimADigestWindow", Effect = "Allow", Action = ["dynamodb:PutItem"], Resource = var.table_arn,
    Condition = { "ForAllValues:StringLike" = { "dynamodb:LeadingKeys" = ["USER#*"] } } },
    { Effect = "Allow", Action = ["dynamodb:Query"], Resource = "${var.table_arn}/index/GSI2",
    Condition = { "ForAllValues:StringLike" = { "dynamodb:LeadingKeys" = ["DIGEST#*"] } } },
    { Effect = "Allow", Action = ["s3:GetObject"], Resource = local.resume_items },
    { Effect = "Allow", Action = ["secretsmanager:GetSecretValue"], Resource = var.signing_key_secret_arn },
    { Effect = "Allow", Action = ["ses:SendRawEmail"], Resource = "arn:aws:ses:${local.region}:${local.account}:identity/*",
    Condition = { StringEquals = { "ses:FromAddress" = var.ses_sender_address } } },
  ] })
}

resource "aws_lambda_function" "notifier" {
  function_name = local.notifier
  role          = aws_iam_role.notifier.arn
  package_type  = "Image"
  image_uri     = var.notifier_image_uri
  architectures = ["x86_64"]
  timeout       = 120
  memory_size   = 256
  environment {
    variables = {
      TABLE_NAME              = var.table_name
      RESUMES_BUCKET          = var.resumes_bucket_name
      SES_SENDER_ADDRESS      = var.ses_sender_address
      SIGNING_KEY_SECRET_ARN  = var.signing_key_secret_arn
      CLOUDFRONT_KEY_PAIR_ID  = var.cloudfront_key_pair_id
      RESUME_LINK_DOMAIN      = var.resume_link_domain
      DIGEST_LINK_TTL_SECONDS = tostring(var.digest_link_ttl_seconds)
    }
  }
  depends_on = [aws_iam_role_policy.notifier, aws_cloudwatch_log_group.notifier]
}

# The Renderer's instant invoke is asynchronous (DEL-021). Retrying is safe:
# the Notifier re-reads the match and sends at most once (DEL-018).
resource "aws_lambda_function_event_invoke_config" "notifier" {
  function_name                = aws_lambda_function.notifier.function_name
  maximum_retry_attempts       = 2
  maximum_event_age_in_seconds = 3600
}

# --- The digest schedules (criterion 2, DEL-019, DEL-026) -------------------------------------

resource "aws_scheduler_schedule_group" "digests" {
  name = "${var.name_prefix}-digests"
}

resource "aws_iam_role" "scheduler" {
  name                 = "${var.name_prefix}-digest-schedule"
  permissions_boundary = var.permissions_boundary_arn
  assume_role_policy = jsonencode({ Version = "2012-10-17", Statement = [{
    Effect = "Allow", Principal = { Service = "scheduler.amazonaws.com" }, Action = "sts:AssumeRole",
    Condition = { StringEquals = { "aws:SourceAccount" = local.account },
    ArnEquals = { "aws:SourceArn" = aws_scheduler_schedule_group.digests.arn } }
  }] })
}

resource "aws_iam_role_policy" "scheduler" {
  role = aws_iam_role.scheduler.id
  policy = jsonencode({ Version = "2012-10-17", Statement = [{
    Effect = "Allow", Action = ["lambda:InvokeFunction"], Resource = aws_lambda_function.notifier.arn
  }] })
}

resource "aws_scheduler_schedule" "digest" {
  for_each                     = local.schedules
  name                         = "${var.name_prefix}-${each.key}"
  group_name                   = aws_scheduler_schedule_group.digests.name
  schedule_expression          = each.value.schedule_expression
  schedule_expression_timezone = each.value.schedule_expression_timezone
  state                        = var.schedules_enabled ? "ENABLED" : "DISABLED"
  flexible_time_window { mode = "OFF" }
  target {
    arn      = aws_lambda_function.notifier.arn
    role_arn = aws_iam_role.scheduler.arn
    # jsonencode escapes "<" and ">" as unicode escapes, so Scheduler never substituted
    # <aws.scheduler.scheduled-time> and the Notifier got the literal text (seen live 2026-12-09).
    input = replace(replace(jsonencode(each.value.input), "\\u003c", "<"), "\\u003e", ">")
    retry_policy {
      maximum_event_age_in_seconds = 3600
      maximum_retry_attempts       = 2
    }
  }
  depends_on = [aws_iam_role_policy.scheduler]
}

# --- Alarms (criterion 5) ------------------------------------------------------------------------

resource "aws_cloudwatch_metric_alarm" "render_dlq" {
  alarm_name          = "${var.name_prefix}-render-dlq"
  namespace           = "AWS/SQS"
  metric_name         = "ApproximateNumberOfMessagesVisible"
  dimensions          = { QueueName = var.render_dead_letter_queue_name }
  statistic           = "Maximum"
  period              = 300
  evaluation_periods  = 1
  threshold           = 0
  comparison_operator = "GreaterThanThreshold"
  treat_missing_data  = "notBreaching"
  alarm_actions       = [var.alarm_topic_arn]
}

resource "aws_cloudwatch_metric_alarm" "errors" {
  for_each            = { renderer = aws_lambda_function.renderer.function_name, notifier = aws_lambda_function.notifier.function_name }
  alarm_name          = "${var.name_prefix}-${each.key}-errors"
  namespace           = "AWS/Lambda"
  metric_name         = "Errors"
  dimensions          = { FunctionName = each.value }
  statistic           = "Sum"
  period              = 300
  evaluation_periods  = 1
  threshold           = 0
  comparison_operator = "GreaterThanThreshold"
  treat_missing_data  = "notBreaching"
  alarm_actions       = [var.alarm_topic_arn]
}

# SES publishes Bounce for the whole account; Froop is the only sender in it.
resource "aws_cloudwatch_metric_alarm" "ses_bounces" {
  alarm_name          = "${var.name_prefix}-ses-bounces"
  namespace           = "AWS/SES"
  metric_name         = "Bounce"
  statistic           = "Sum"
  period              = 3600
  evaluation_periods  = 1
  threshold           = 0
  comparison_operator = "GreaterThanThreshold"
  treat_missing_data  = "notBreaching"
  alarm_actions       = [var.alarm_topic_arn]
}
