data "aws_region" "current" {}

locals {
  matcher_base_model_id = replace(var.bedrock_model_matcher, "/^(us|eu|ap)\\./", "")
  matcher_model_arns = [
    "arn:aws:bedrock:*::foundation-model/${local.matcher_base_model_id}",
    "arn:aws:bedrock:${data.aws_region.current.region}:${data.aws_caller_identity.current.account_id}:inference-profile/${var.bedrock_model_matcher}",
  ]
  caps_micro_usd = {
    user_hour     = floor(var.bedrock_caps_usd.user_hour * 1000000 + 0.5)
    platform_hour = floor(var.bedrock_caps_usd.platform_hour * 1000000 + 0.5)
    platform_day  = floor(var.bedrock_caps_usd.platform_day * 1000000 + 0.5)
  }
}

# --- JDM-I03 / OPS-Q14 Render Queue (produced by Matcher, consumed by delivery Renderer) ---

resource "aws_sqs_queue" "render_dlq" {
  name                      = "${var.name_prefix}-render-dlq"
  message_retention_seconds = 1209600
  sqs_managed_sse_enabled   = true
}

resource "aws_sqs_queue" "render" {
  name                       = "${var.name_prefix}-render"
  visibility_timeout_seconds = max(6 * var.renderer_timeout_seconds, 960)
  message_retention_seconds  = 345600
  sqs_managed_sse_enabled    = true
  redrive_policy             = jsonencode({ deadLetterTargetArn = aws_sqs_queue.render_dlq.arn, maxReceiveCount = 5 })
}

resource "aws_sqs_queue_redrive_allow_policy" "render" {
  queue_url            = aws_sqs_queue.render_dlq.id
  redrive_allow_policy = jsonencode({ redrivePermission = "byQueue", sourceQueueArns = [aws_sqs_queue.render.arn] })
}

resource "aws_cloudwatch_metric_alarm" "render_dlq" {
  alarm_name          = "${var.name_prefix}-render-dlq"
  namespace           = "AWS/SQS"
  metric_name         = "ApproximateNumberOfMessagesVisible"
  dimensions          = { QueueName = aws_sqs_queue.render_dlq.name }
  statistic           = "Maximum"
  period              = 300
  evaluation_periods  = 1
  threshold           = 0
  comparison_operator = "GreaterThanThreshold"
  treat_missing_data  = "notBreaching"
  alarm_actions       = [var.alarm_topic_arn]
}

# --- JDM-I02 Match Queue (produced by fanout & recovery, consumed by Matcher) ---

resource "aws_sqs_queue" "match_dlq" {
  name                      = "${var.name_prefix}-match-dlq"
  message_retention_seconds = 1209600
  sqs_managed_sse_enabled   = true
}

locals {
  match_visibility_seconds = 720
}

resource "aws_sqs_queue" "match" {
  lifecycle {
    precondition {
      condition     = var.matcher_lease_seconds < local.match_visibility_seconds
      error_message = "The Matcher ranking lease must expire before match queue visibility ends."
    }
  }

  name                       = "${var.name_prefix}-match"
  visibility_timeout_seconds = local.match_visibility_seconds
  message_retention_seconds  = 345600
  sqs_managed_sse_enabled    = true
  redrive_policy             = jsonencode({ deadLetterTargetArn = aws_sqs_queue.match_dlq.arn, maxReceiveCount = 5 })
}

resource "aws_sqs_queue_redrive_allow_policy" "match" {
  queue_url            = aws_sqs_queue.match_dlq.id
  redrive_allow_policy = jsonencode({ redrivePermission = "byQueue", sourceQueueArns = [aws_sqs_queue.match.arn] })
}

resource "aws_cloudwatch_metric_alarm" "match_dlq" {
  alarm_name          = "${var.name_prefix}-match-dlq"
  namespace           = "AWS/SQS"
  metric_name         = "ApproximateNumberOfMessagesVisible"
  dimensions          = { QueueName = aws_sqs_queue.match_dlq.name }
  statistic           = "Maximum"
  period              = 300
  evaluation_periods  = 1
  threshold           = 0
  comparison_operator = "GreaterThanThreshold"
  treat_missing_data  = "notBreaching"
  alarm_actions       = [var.alarm_topic_arn]
}

# --- Matcher Lambda, Recovery Schedule, Async DLQs, and Alarms (JDM-T10 / OPS-I05) ---

resource "aws_sqs_queue" "matcher_recovery_async_dlq" {
  count                     = var.matcher_image_uri != null ? 1 : 0
  name                      = "${var.name_prefix}-matcher-recovery-async-dlq"
  message_retention_seconds = 1209600
  sqs_managed_sse_enabled   = true
}

resource "aws_sqs_queue" "matcher_recovery_schedule_dlq" {
  count                     = var.matcher_image_uri != null ? 1 : 0
  name                      = "${var.name_prefix}-matcher-recovery-schedule-dlq"
  message_retention_seconds = 1209600
  sqs_managed_sse_enabled   = true
}

resource "aws_iam_role" "matcher" {
  count                = var.matcher_image_uri != null ? 1 : 0
  name                 = "${var.name_prefix}-matcher"
  permissions_boundary = var.permissions_boundary_arn
  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect    = "Allow"
      Principal = { Service = "lambda.amazonaws.com" }
      Action    = "sts:AssumeRole"
    }]
  })
}

resource "aws_cloudwatch_log_group" "matcher" {
  count             = var.matcher_image_uri != null ? 1 : 0
  name              = "/aws/lambda/${var.name_prefix}-matcher"
  retention_in_days = var.log_retention_days
}

resource "aws_iam_role_policy" "matcher" {
  count = var.matcher_image_uri != null ? 1 : 0
  role  = aws_iam_role.matcher[0].id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Effect   = "Allow"
        Action   = ["logs:CreateLogStream", "logs:PutLogEvents"]
        Resource = "${aws_cloudwatch_log_group.matcher[0].arn}:*"
      },
      {
        Effect   = "Allow"
        Action   = ["sqs:ReceiveMessage", "sqs:DeleteMessage", "sqs:GetQueueAttributes", "sqs:SendMessage"]
        Resource = aws_sqs_queue.match.arn
      },
      {
        Effect   = "Allow"
        Action   = ["sqs:SendMessage"]
        Resource = [aws_sqs_queue.render.arn, aws_sqs_queue.matcher_recovery_async_dlq[0].arn]
      },
      {
        Effect = "Allow"
        Action = [
          "dynamodb:GetItem",
          "dynamodb:BatchGetItem",
          "dynamodb:Query",
          "dynamodb:Scan",
          "dynamodb:PutItem",
          "dynamodb:UpdateItem",
          "dynamodb:DeleteItem",
          "dynamodb:ConditionCheckItem",
        ]
        Resource = [var.table_arn, "${var.table_arn}/index/GSI1"]
      },
      {
        Effect   = "Allow"
        Action   = ["bedrock:InvokeModel"]
        Resource = local.matcher_model_arns
      },
    ]
  })
}

resource "aws_lambda_function" "matcher" {
  count         = var.matcher_image_uri != null ? 1 : 0
  function_name = "${var.name_prefix}-matcher"
  role          = aws_iam_role.matcher[0].arn
  package_type  = "Image"
  image_uri     = var.matcher_image_uri
  architectures = ["x86_64"]
  timeout       = 120
  memory_size   = 512
  environment {
    variables = {
      TABLE_NAME                      = var.table_name
      MATCH_QUEUE_URL                 = aws_sqs_queue.match.url
      RENDER_QUEUE_URL                = aws_sqs_queue.render.url
      BEDROCK_MODEL_MATCHER           = var.bedrock_model_matcher
      MATCHER_RANKER                  = var.matcher_ranker
      COST_CAP_USER_PER_HOUR          = tostring(local.caps_micro_usd.user_hour)
      COST_CAP_PLATFORM_PER_HOUR      = tostring(local.caps_micro_usd.platform_hour)
      COST_CAP_PLATFORM_PER_DAY       = tostring(local.caps_micro_usd.platform_day)
      BEDROCK_PRICING_VERSION         = var.bedrock_pricing_version
      BEDROCK_PRICING                 = jsonencode(var.bedrock_pricing)
      MATCHER_LEASE_SECONDS           = tostring(var.matcher_lease_seconds)
      MATCHER_MAX_ATTEMPTS            = tostring(var.matcher_max_attempts)
      MATCHER_MAX_INPUT_TOKENS        = tostring(var.matcher_max_input_tokens)
      MATCHER_MAX_OUTPUT_TOKENS       = tostring(var.matcher_max_output_tokens)
      MATCHER_BEDROCK_TIMEOUT_SECONDS = tostring(var.matcher_bedrock_timeout_seconds)
      MATCHER_RECOVERY_LEASE_SECONDS  = tostring(var.matcher_recovery_lease_seconds)
      MATCHER_RECOVERY_PAGE_SIZE      = tostring(var.matcher_recovery_page_size)
      MATCHER_RECOVERY_MAX_PAGES      = tostring(var.matcher_recovery_max_pages)
      MATCHER_RECOVERY_RESERVE_MS     = tostring(var.matcher_recovery_reserve_ms)
    }
  }
  depends_on = [aws_iam_role_policy.matcher, aws_cloudwatch_log_group.matcher]
}

resource "aws_lambda_event_source_mapping" "match" {
  count                   = var.matcher_image_uri != null ? 1 : 0
  event_source_arn        = aws_sqs_queue.match.arn
  function_name           = aws_lambda_function.matcher[0].arn
  batch_size              = 1
  function_response_types = ["ReportBatchItemFailures"]
  scaling_config { maximum_concurrency = 2 }
}

resource "aws_lambda_function_event_invoke_config" "matcher" {
  count                        = var.matcher_image_uri != null ? 1 : 0
  function_name                = aws_lambda_function.matcher[0].function_name
  maximum_retry_attempts       = 2
  maximum_event_age_in_seconds = 3600
  destination_config {
    on_failure {
      destination = aws_sqs_queue.matcher_recovery_async_dlq[0].arn
    }
  }
}

resource "aws_scheduler_schedule_group" "matcher_recovery" {
  count = var.matcher_image_uri != null ? 1 : 0
  name  = "${var.name_prefix}-matcher-recovery"
}

resource "aws_iam_role" "matcher_recovery_scheduler" {
  count                = var.matcher_image_uri != null ? 1 : 0
  name                 = "${var.name_prefix}-matcher-recovery-schedule"
  permissions_boundary = var.permissions_boundary_arn
  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect    = "Allow"
      Principal = { Service = "scheduler.amazonaws.com" }
      Action    = "sts:AssumeRole"
      Condition = {
        StringEquals = { "aws:SourceAccount" = data.aws_caller_identity.current.account_id }
        ArnEquals    = { "aws:SourceArn" = aws_scheduler_schedule_group.matcher_recovery[0].arn }
      }
    }]
  })
}

resource "aws_iam_role_policy" "matcher_recovery_scheduler" {
  count = var.matcher_image_uri != null ? 1 : 0
  role  = aws_iam_role.matcher_recovery_scheduler[0].id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Effect   = "Allow"
        Action   = ["lambda:InvokeFunction"]
        Resource = [aws_lambda_function.matcher[0].arn]
      },
      {
        Effect   = "Allow"
        Action   = ["sqs:SendMessage"]
        Resource = [aws_sqs_queue.matcher_recovery_schedule_dlq[0].arn]
      },
    ]
  })
}

resource "aws_scheduler_schedule" "matcher_recovery" {
  count                        = var.matcher_image_uri != null ? 1 : 0
  name                         = "${var.name_prefix}-matcher-recovery-hourly"
  group_name                   = aws_scheduler_schedule_group.matcher_recovery[0].name
  schedule_expression          = "cron(47 * * * ? *)"
  schedule_expression_timezone = "UTC"
  state                        = var.schedule_enabled ? "ENABLED" : "DISABLED"
  flexible_time_window { mode = "OFF" }
  target {
    arn      = aws_lambda_function.matcher[0].arn
    role_arn = aws_iam_role.matcher_recovery_scheduler[0].arn
    input    = jsonencode({ schemaVersion = 1, task = "matcher_recovery" })
    retry_policy {
      maximum_event_age_in_seconds = 3600
      maximum_retry_attempts       = 2
    }
    dead_letter_config { arn = aws_sqs_queue.matcher_recovery_schedule_dlq[0].arn }
  }
  depends_on = [aws_iam_role_policy.matcher_recovery_scheduler]
}

resource "aws_cloudwatch_metric_alarm" "matcher_errors" {
  for_each = var.matcher_image_uri != null ? {
    lambda      = { namespace = "AWS/Lambda", metric = "Errors" }
    record      = { namespace = "Froop/Matcher", metric = "FailedRecords" }
    destination = { namespace = "AWS/Lambda", metric = "DestinationDeliveryFailures" }
  } : {}
  alarm_name          = "${var.name_prefix}-matcher-${each.key}-errors"
  namespace           = each.value.namespace
  metric_name         = each.value.metric
  dimensions          = { FunctionName = aws_lambda_function.matcher[0].function_name }
  statistic           = "Sum"
  period              = 300
  evaluation_periods  = 1
  threshold           = 0
  comparison_operator = "GreaterThanThreshold"
  treat_missing_data  = "notBreaching"
  alarm_actions       = [var.alarm_topic_arn]
}

resource "aws_cloudwatch_metric_alarm" "matcher_recovery_dlq" {
  for_each = var.matcher_image_uri != null ? {
    schedule = aws_sqs_queue.matcher_recovery_schedule_dlq[0].name
    async    = aws_sqs_queue.matcher_recovery_async_dlq[0].name
  } : {}
  alarm_name          = "${var.name_prefix}-matcher-recovery-${each.key}-dlq"
  namespace           = "AWS/SQS"
  metric_name         = "ApproximateNumberOfMessagesVisible"
  dimensions          = { QueueName = each.value }
  statistic           = "Maximum"
  period              = 300
  evaluation_periods  = 1
  threshold           = 0
  comparison_operator = "GreaterThanThreshold"
  treat_missing_data  = "notBreaching"
  alarm_actions       = [var.alarm_topic_arn]
}
