data "aws_caller_identity" "current" {}

resource "aws_sqs_queue" "dead_letter" {
  name                      = "${var.name_prefix}-discovery-dlq"
  message_retention_seconds = 1209600
  sqs_managed_sse_enabled   = true
}

resource "aws_sqs_queue" "scrape" {
  name                       = "${var.name_prefix}-discovery"
  visibility_timeout_seconds = 720
  message_retention_seconds  = 345600
  sqs_managed_sse_enabled    = true
  redrive_policy             = jsonencode({ deadLetterTargetArn = aws_sqs_queue.dead_letter.arn, maxReceiveCount = 5 })
}

resource "aws_sqs_queue_redrive_allow_policy" "discovery" {
  queue_url            = aws_sqs_queue.dead_letter.id
  redrive_allow_policy = jsonencode({ redrivePermission = "byQueue", sourceQueueArns = [aws_sqs_queue.scrape.arn] })
}

resource "aws_iam_role" "scraper" {
  name                 = "${var.name_prefix}-scraper"
  permissions_boundary = var.permissions_boundary_arn
  assume_role_policy = jsonencode({ Version = "2012-10-17", Statement = [{
    Effect = "Allow", Principal = { Service = "lambda.amazonaws.com" }, Action = "sts:AssumeRole"
  }] })
}

resource "aws_cloudwatch_log_group" "scraper" {
  name              = "/aws/lambda/${var.name_prefix}-scraper"
  retention_in_days = 14
}

resource "aws_iam_role_policy" "scraper" {
  role = aws_iam_role.scraper.id
  policy = jsonencode({ Version = "2012-10-17", Statement = [
    { Effect = "Allow", Action = ["logs:CreateLogStream", "logs:PutLogEvents"], Resource = "${aws_cloudwatch_log_group.scraper.arn}:*" },
    { Effect = "Allow", Action = ["sqs:ReceiveMessage", "sqs:DeleteMessage", "sqs:GetQueueAttributes", "sqs:SendMessage"], Resource = aws_sqs_queue.scrape.arn },
    { Effect = "Allow", Action = ["dynamodb:GetItem", "dynamodb:BatchGetItem", "dynamodb:PutItem", "dynamodb:UpdateItem", "dynamodb:ConditionCheckItem"], Resource = var.table_arn,
    Condition = { "ForAllValues:StringLike" = { "dynamodb:LeadingKeys" = ["SOURCE#jobicy.engineering", "POSTING#jobicy.*"] } } }
  ] })
}

resource "aws_lambda_function" "scraper" {
  function_name = "${var.name_prefix}-scraper"
  role          = aws_iam_role.scraper.arn
  package_type  = "Image"
  image_uri     = var.image_uri
  architectures = ["x86_64"]
  timeout       = 120
  memory_size   = 256
  # SQS limits event-source concurrency to two; the DynamoDB lease serializes
  # feed access. Reserved concurrency also caps manual invocations.
  reserved_concurrent_executions = 2
  environment {
    variables = {
      TABLE_NAME                 = var.table_name
      SCRAPE_QUEUE_URL           = aws_sqs_queue.scrape.url
      DISCOVERY_MAX_PAGES        = tostring(var.max_pages)
      DISCOVERY_LEASE_SECONDS    = "180"
      DISCOVERY_INTERVAL_SECONDS = "3600"
    }
  }
  depends_on = [aws_iam_role_policy.scraper, aws_cloudwatch_log_group.scraper]
}

resource "aws_lambda_event_source_mapping" "scrape" {
  event_source_arn        = aws_sqs_queue.scrape.arn
  function_name           = aws_lambda_function.scraper.arn
  batch_size              = 1
  function_response_types = ["ReportBatchItemFailures"]
  scaling_config { maximum_concurrency = 2 }
}

resource "aws_scheduler_schedule_group" "discovery" {
  name = "${var.name_prefix}-discovery"
}

resource "aws_iam_role" "scheduler" {
  name                 = "${var.name_prefix}-discovery-schedule"
  permissions_boundary = var.permissions_boundary_arn
  assume_role_policy = jsonencode({ Version = "2012-10-17", Statement = [{
    Effect = "Allow", Principal = { Service = "scheduler.amazonaws.com" }, Action = "sts:AssumeRole",
    Condition = { StringEquals = { "aws:SourceAccount" = data.aws_caller_identity.current.account_id },
    ArnEquals = { "aws:SourceArn" = aws_scheduler_schedule_group.discovery.arn } }
  }] })
}

resource "aws_iam_role_policy" "scheduler" {
  role = aws_iam_role.scheduler.id
  policy = jsonencode({ Version = "2012-10-17", Statement = [{
    Effect = "Allow", Action = ["sqs:SendMessage"], Resource = [aws_sqs_queue.scrape.arn, aws_sqs_queue.dead_letter.arn]
  }] })
}

resource "aws_scheduler_schedule" "discovery" {
  name                         = "${var.name_prefix}-jobicy-hourly"
  group_name                   = aws_scheduler_schedule_group.discovery.name
  schedule_expression          = "cron(17 * * * ? *)"
  schedule_expression_timezone = "UTC"
  state                        = var.schedule_enabled ? "ENABLED" : "DISABLED"
  flexible_time_window { mode = "OFF" }
  target {
    arn      = aws_sqs_queue.scrape.arn
    role_arn = aws_iam_role.scheduler.arn
    input    = jsonencode({ schemaVersion = 1, sourceId = "jobicy.engineering" })
    retry_policy {
      maximum_event_age_in_seconds = 3600
      maximum_retry_attempts       = 2
    }
    dead_letter_config { arn = aws_sqs_queue.dead_letter.arn }
  }
  depends_on = [aws_iam_role_policy.scheduler]
}

resource "aws_cloudwatch_metric_alarm" "dlq" {
  alarm_name          = "${var.name_prefix}-discovery-dlq"
  namespace           = "AWS/SQS"
  metric_name         = "ApproximateNumberOfMessagesVisible"
  dimensions          = { QueueName = aws_sqs_queue.dead_letter.name }
  statistic           = "Maximum"
  period              = 300
  evaluation_periods  = 1
  threshold           = 0
  comparison_operator = "GreaterThanThreshold"
  treat_missing_data  = "notBreaching"
  alarm_actions       = [var.alarm_topic_arn]
}

resource "aws_cloudwatch_metric_alarm" "worker_errors" {
  for_each = {
    lambda = { namespace = "AWS/Lambda", metric = "Errors" }
    record = { namespace = "Froop/Discovery", metric = "FailedRecords" }
  }
  alarm_name          = "${var.name_prefix}-discovery-${each.key}-errors"
  namespace           = each.value.namespace
  metric_name         = each.value.metric
  dimensions          = { FunctionName = aws_lambda_function.scraper.function_name }
  statistic           = "Sum"
  period              = 300
  evaluation_periods  = 1
  threshold           = 0
  comparison_operator = "GreaterThanThreshold"
  treat_missing_data  = "notBreaching"
  alarm_actions       = [var.alarm_topic_arn]
}
