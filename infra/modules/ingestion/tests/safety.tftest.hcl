mock_provider "aws" {
  mock_data "aws_caller_identity" {
    defaults = { account_id = "123456789012" }
  }
  mock_data "aws_region" {
    defaults = { region = "us-east-1", name = "us-east-1" }
  }
  mock_resource "aws_lambda_function" {
    defaults = { arn = "arn:aws:lambda:us-east-1:123456789012:function:froop-dev-matcher" }
  }
  mock_resource "aws_iam_role" {
    defaults = { arn = "arn:aws:iam::123456789012:role/froop-dev-mock" }
  }
  mock_resource "aws_cloudwatch_log_group" {
    defaults = { arn = "arn:aws:logs:us-east-1:123456789012:log-group:/aws/lambda/froop-dev-mock" }
  }
  mock_resource "aws_sqs_queue" {
    defaults = { arn = "arn:aws:sqs:us-east-1:123456789012:froop-dev-mock", url = "https://sqs.us-east-1.amazonaws.com/123456789012/froop-dev-mock" }
  }
  mock_resource "aws_scheduler_schedule_group" {
    defaults = { arn = "arn:aws:scheduler:us-east-1:123456789012:schedule-group/froop-dev-matcher-recovery" }
  }
}
variables {
  table_name      = "froop-dev"
  table_arn       = "arn:aws:dynamodb:us-east-1:123456789012:table/froop-dev"
  image_uri       = "123456789012.dkr.ecr.us-east-1.amazonaws.com/froop-scraper@sha256:aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"
  alarm_topic_arn = "arn:aws:sns:us-east-1:123456789012:froop-alerts"
}
run "reject_lease_equal_to_visibility" {
  command = plan
  variables {
    matcher_lease_seconds = 720
  }
  expect_failures = [aws_sqs_queue.match]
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

run "matcher_and_render_queue_safe_defaults" {
  command = plan
  variables {
    matcher_image_uri        = "123456789012.dkr.ecr.us-east-1.amazonaws.com/froop-matcher@sha256:bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb"
    renderer_timeout_seconds = 160
  }
  assert {
    condition     = aws_sqs_queue.render.visibility_timeout_seconds == 960 && aws_sqs_queue.match.visibility_timeout_seconds == 720
    error_message = "Render queue must cover 6x renderer timeout and match queue must cover 6x 120s Matcher timeout."
  }
  assert {
    condition     = aws_scheduler_schedule.matcher_recovery[0].state == "DISABLED" && aws_scheduler_schedule.matcher_recovery[0].schedule_expression == "cron(47 * * * ? *)"
    error_message = "Matcher recovery schedule starts disabled at minute 47 UTC."
  }
  assert {
    condition     = aws_lambda_function.matcher[0].timeout == 120 && aws_lambda_function_event_invoke_config.matcher[0].maximum_retry_attempts == 2 && aws_lambda_function_event_invoke_config.matcher[0].maximum_event_age_in_seconds == 3600
    error_message = "Matcher Lambda uses 120s timeout and bounded async failure handling."
  }
  assert {
    condition     = tonumber(aws_lambda_function.matcher[0].environment[0].variables.MATCHER_LEASE_SECONDS) > aws_lambda_function.matcher[0].timeout && tonumber(aws_lambda_function.matcher[0].environment[0].variables.MATCHER_RECOVERY_LEASE_SECONDS) > aws_lambda_function.matcher[0].timeout
    error_message = "Matcher work and recovery leases must outlast the Lambda timeout."
  }
  assert {
    condition     = one(aws_lambda_event_source_mapping.match[0].scaling_config).maximum_concurrency == 2 && aws_lambda_event_source_mapping.match[0].batch_size == 1 && contains(aws_lambda_event_source_mapping.match[0].function_response_types, "ReportBatchItemFailures")
    error_message = "Matcher ESM must bound concurrency, keep batch size 1, and report batch item failures."
  }
  assert {
    condition     = aws_lambda_function.matcher[0].environment[0].variables.MATCHER_MAX_INPUT_TOKENS == "48000" && aws_lambda_function.matcher[0].environment[0].variables.MATCHER_MAX_OUTPUT_TOKENS == "4096"
    error_message = "Matcher input/output limits must cover conservative UTF-8 byte-fallback sizing on realistic postings and full-page banks."
  }
  assert {
    condition     = aws_lambda_function.matcher[0].environment[0].variables.MATCHER_RANKER == "bedrock"
    error_message = "MATCHER_RANKER must default to bedrock (JDM-T14 criterion 1)."
  }
}

run "matcher_least_privilege_iam_and_dlq_alarms" {
  command = apply
  variables {
    matcher_image_uri       = "123456789012.dkr.ecr.us-east-1.amazonaws.com/froop-matcher@sha256:bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb"
    bedrock_pricing_version = "expected-v1"
    bedrock_pricing         = { version = "supplied-v1", regions = {} }
    bedrock_caps_usd        = { user_hour = 0.000001, platform_hour = 5, platform_day = 1.5 }
  }
  assert {
    condition = alltrue([
      !strcontains(aws_iam_role_policy.matcher[0].policy, "s3:"),
      !strcontains(aws_iam_role_policy.matcher[0].policy, "secretsmanager:"),
      !strcontains(aws_iam_role_policy.matcher[0].policy, "lambda:InvokeFunction"),
      !strcontains(aws_iam_role_policy.matcher[0].policy, "foundation-model/*"),
      strcontains(aws_iam_role_policy.matcher[0].policy, "foundation-model/amazon.nova-micro-v1:0"),
      strcontains(aws_iam_role_policy.matcher[0].policy, "inference-profile/us.amazon.nova-micro-v1:0"),
      strcontains(aws_iam_role_policy.matcher[0].policy, "/index/GSI1"),
    ])
    error_message = "Matcher IAM must exclude S3/secrets/Lambda invoke/wildcard Bedrock and allow only configured model + table + GSI1."
  }
  assert {
    condition = alltrue([
      aws_lambda_function.matcher[0].environment[0].variables.COST_CAP_USER_PER_HOUR == "1",
      aws_lambda_function.matcher[0].environment[0].variables.COST_CAP_PLATFORM_PER_HOUR == "5000000",
      aws_lambda_function.matcher[0].environment[0].variables.COST_CAP_PLATFORM_PER_DAY == "1500000",
      aws_lambda_function.matcher[0].environment[0].variables.BEDROCK_PRICING_VERSION == "expected-v1",
      jsondecode(aws_lambda_function.matcher[0].environment[0].variables.BEDROCK_PRICING).version == "supplied-v1",
    ])
    error_message = "Matcher budget caps and pricing version must match OPS-I05 amendment A."
  }
}

run "matcher_ranker_accepts_lexical_and_rejects_unknown" {
  command = plan
  variables {
    matcher_image_uri = "123456789012.dkr.ecr.us-east-1.amazonaws.com/froop-matcher@sha256:bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb"
    matcher_ranker    = "lexical"
  }
  assert {
    condition     = aws_lambda_function.matcher[0].environment[0].variables.MATCHER_RANKER == "lexical"
    error_message = "matcher_ranker = lexical must propagate to MATCHER_RANKER on the Matcher Lambda."
  }
}

run "reject_invalid_matcher_ranker" {
  command = plan
  variables {
    matcher_ranker = "external"
  }
  expect_failures = [var.matcher_ranker]
}
