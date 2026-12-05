mock_provider "aws" {
  mock_data "aws_caller_identity" {
    defaults = { account_id = "123456789012" }
  }
}
variables {
  table_name      = "froop-dev"
  table_arn       = "arn:aws:dynamodb:us-east-1:123456789012:table/froop-dev"
  image_uri       = "123456789012.dkr.ecr.us-east-1.amazonaws.com/froop-scraper@sha256:aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"
  alarm_topic_arn = "arn:aws:sns:us-east-1:123456789012:froop-alerts"
}
run "safe_defaults" {
  command = plan
  assert {
    condition     = aws_scheduler_schedule.discovery.state == "DISABLED"
    error_message = "New environments must not begin polling on first apply."
  }
  assert {
    condition     = aws_sqs_queue.scrape.visibility_timeout_seconds >= 6 * aws_lambda_function.scraper.timeout
    error_message = "SQS visibility must cover Lambda execution and retry throttling."
  }
  assert {
    condition     = tonumber(aws_lambda_function.scraper.environment[0].variables.DISCOVERY_LEASE_SECONDS) > aws_lambda_function.scraper.timeout
    error_message = "Lease must outlast the Lambda hard timeout."
  }
  assert {
    condition     = (aws_lambda_function.scraper.reserved_concurrent_executions == null || aws_lambda_function.scraper.reserved_concurrent_executions == -1) && one(aws_lambda_event_source_mapping.scrape.scaling_config).maximum_concurrency == 2 && aws_lambda_event_source_mapping.scrape.batch_size == 1
    error_message = "Discovery concurrency and message batches must remain bounded."
  }
  assert {
    condition     = aws_scheduler_schedule.discovery.schedule_expression == "cron(17 * * * ? *)"
    error_message = "Discovery must run hourly away from minute zero."
  }
  assert {
    condition     = contains(aws_lambda_event_source_mapping.scrape.function_response_types, "ReportBatchItemFailures")
    error_message = "Failed messages must be retried rather than acknowledged."
  }
}

run "configured_worker" {
  command = plan
  variables {
    discovery_lease_seconds    = 240
    discovery_interval_seconds = 7200
    log_retention_days         = 30
  }
  assert {
    condition = alltrue([
      aws_lambda_function.scraper.environment[0].variables.DISCOVERY_LEASE_SECONDS == "240",
      aws_lambda_function.scraper.environment[0].variables.DISCOVERY_INTERVAL_SECONDS == "7200",
      aws_cloudwatch_log_group.scraper.retention_in_days == 30,
    ])
    error_message = "Worker configuration must reach the Lambda and its log group."
  }
}
