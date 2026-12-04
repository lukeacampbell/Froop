# EB-T07: plan-only checks with a mocked AWS provider (no account, no credentials).
mock_provider "aws" {
  mock_data "aws_caller_identity" {
    defaults = { account_id = "123456789012" }
  }
  mock_data "aws_region" {
    defaults = { region = "us-east-1" }
  }
  mock_resource "aws_lambda_function" {
    defaults = { arn = "arn:aws:lambda:us-east-1:123456789012:function:froop-dev-notifier" }
  }
  mock_resource "aws_iam_role" {
    defaults = { arn = "arn:aws:iam::123456789012:role/froop-dev-mock" }
  }
  mock_resource "aws_cloudwatch_log_group" {
    defaults = { arn = "arn:aws:logs:us-east-1:123456789012:log-group:/aws/lambda/froop-dev-mock" }
  }
  mock_resource "aws_sqs_queue" {
    defaults = { arn = "arn:aws:sqs:us-east-1:123456789012:froop-dev-parser-dlq", url = "https://sqs.us-east-1.amazonaws.com/123456789012/froop-dev-parser-dlq" }
  }
  mock_resource "aws_scheduler_schedule_group" {
    defaults = { arn = "arn:aws:scheduler:us-east-1:123456789012:schedule-group/froop-dev-digests" }
  }
}

variables {
  table_name                              = "froop-dev"
  table_arn                               = "arn:aws:dynamodb:us-east-1:123456789012:table/froop-dev"
  resumes_bucket_name                     = "froop-dev-resumes"
  resumes_bucket_arn                      = "arn:aws:s3:::froop-dev-resumes"
  renderer_image_uri                      = "123456789012.dkr.ecr.us-east-1.amazonaws.com/froop-renderer@sha256:aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"
  notifier_image_uri                      = "123456789012.dkr.ecr.us-east-1.amazonaws.com/froop-notifier@sha256:bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb"
  render_queue_arn                        = "arn:aws:sqs:us-east-1:123456789012:froop-dev-render"
  render_dead_letter_queue_name           = "froop-dev-render-dlq"
  render_queue_visibility_timeout_seconds = 960
  ses_sender_address                      = "froop@example.com"
  signing_key_secret_arn                  = "arn:aws:secretsmanager:us-east-1:123456789012:secret:froop-dev-signing-AbCdEf"
  cloudfront_key_pair_id                  = "K2JCJMDEHXQW5F"
  resume_link_domain                      = "d111111abcdef8.cloudfront.net"
  alarm_topic_arn                         = "arn:aws:sns:us-east-1:123456789012:froop-alerts"
  uploads_bucket_name                     = "froop-dev-uploads"
  uploads_bucket_arn                      = "arn:aws:s3:::froop-dev-uploads"
  parser_image_uri                        = "123456789012.dkr.ecr.us-east-1.amazonaws.com/froop-parser@sha256:cccccccccccccccccccccccccccccccccccccccccccccccccccccccccccccccc"
  bedrock_model_parser_leftovers          = "us.anthropic.claude-haiku-4-5-20251001-v1:0"
}


run "parser_function" {
  command = plan
  assert {
    condition     = aws_lambda_function.parser.timeout == 120 && aws_lambda_function.parser.memory_size == 512
    error_message = "Criterion 1: 120 seconds and 512 MB (EB-025)."
  }
  assert {
    condition     = aws_lambda_function.parser.image_uri != aws_lambda_function.renderer.image_uri
    error_message = "Criterion 1: the parser has its own image, without TeX."
  }
  assert {
    condition     = aws_lambda_function.parser.environment[0].variables.BEDROCK_MODEL_PARSER_LEFTOVERS == var.bedrock_model_parser_leftovers
    error_message = "The model comes from configuration (OPS-006)."
  }
  assert {
    condition     = aws_lambda_function.parser.environment[0].variables.UPLOAD_CLAIM_SECONDS == tostring(aws_lambda_function.parser.timeout)
    error_message = "A parse claim lasts exactly one run, so a timed-out run's claim expires when it does (EB-T05)."
  }
}

run "trigger" {
  command = plan
  assert {
    condition     = aws_s3_bucket_notification.uploads.lambda_function[0].filter_prefix == "uploads/" && contains(aws_s3_bucket_notification.uploads.lambda_function[0].events, "s3:ObjectCreated:*")
    error_message = "Criterion 2: objects created under uploads/ start the parser."
  }
  assert {
    condition     = aws_lambda_permission.uploads.principal == "s3.amazonaws.com" && aws_lambda_permission.uploads.source_arn == var.uploads_bucket_arn
    error_message = "Only the uploads bucket may invoke the parser."
  }
}

run "retries_and_dlq" {
  command = apply
  assert {
    condition     = aws_lambda_function_event_invoke_config.parser.maximum_retry_attempts == 1
    error_message = "Criterion 6: one asynchronous retry (EB-025)."
  }
  assert {
    condition     = aws_lambda_function_event_invoke_config.parser.destination_config[0].on_failure[0].destination == aws_sqs_queue.parser_dead_letter.arn
    error_message = "Criterion 6: failed runs go to the parser's DLQ."
  }
  assert {
    condition     = aws_cloudwatch_metric_alarm.parser_dlq.threshold == 0 && aws_cloudwatch_metric_alarm.parser_dlq.comparison_operator == "GreaterThanThreshold"
    error_message = "Criterion 6: DLQ depth above 0 alarms (EB-021)."
  }
}

run "least_privilege" {
  command = apply
  assert {
    condition     = strcontains(aws_iam_role_policy.parser.policy, "arn:aws:s3:::froop-dev-uploads/uploads/*") && !strcontains(aws_iam_role_policy.parser.policy, "s3:PutObject") && !strcontains(aws_iam_role_policy.parser.policy, "resume/")
    error_message = "Criterion 3: the parser only reads uploads/."
  }
  assert {
    condition     = strcontains(aws_iam_role_policy.parser.policy, "foundation-model/anthropic.claude-haiku-4-5-20251001-v1:0") && strcontains(aws_iam_role_policy.parser.policy, "inference-profile/us.anthropic.claude-haiku-4-5-20251001-v1:0") && !strcontains(aws_iam_role_policy.parser.policy, "foundation-model/*")
    error_message = "Criterion 3: only the configured model."
  }
  assert {
    condition     = strcontains(aws_iam_role_policy.parser.policy, "COST#*") && strcontains(aws_iam_role_policy.parser.policy, "USER#*") && !strcontains(aws_iam_role_policy.parser.policy, "secretsmanager") && !strcontains(aws_iam_role_policy.parser.policy, "ses:")
    error_message = "Criterion 3: DOC# items and cost records; no key, no email."
  }
}

run "timeout_must_cover_bedrock" {
  command = plan
  variables {
    parser = { timeout_seconds = 30, memory_mb = 512, max_retry_attempts = 1, time_limit_seconds = 10, pending_timeout_seconds = 600,
    max_leftover_sections = 3, max_section_chars = 6000, max_output_tokens = 1500, bedrock_timeout_seconds = 20, request_overhead_tokens = 1000 }
  }
  expect_failures = [var.parser]
}

run "shared_budget_config" {
  command = plan
  variables {
    bedrock_pricing_version = "expected-release"
    bedrock_pricing         = { version = "supplied-release", regions = {} }
    bedrock_caps_usd        = { user_hour = 0.000001, platform_hour = 5, platform_day = 1.50 }
  }
  assert {
    condition = alltrue([
      aws_lambda_function.parser.environment[0].variables.COST_CAP_USER_PER_HOUR == "1",
      aws_lambda_function.parser.environment[0].variables.COST_CAP_PLATFORM_PER_HOUR == "5000000",
      aws_lambda_function.parser.environment[0].variables.COST_CAP_PLATFORM_PER_DAY == "1500000",
      aws_lambda_function.parser.environment[0].variables.BEDROCK_PRICING_VERSION == "expected-release",
      jsondecode(aws_lambda_function.parser.environment[0].variables.BEDROCK_PRICING).version == "supplied-release",
    ])
    error_message = "Convert USD to micro-USD once and pass the independent version pin unchanged."
  }
}

run "caps_must_be_whole_micro_usd" {
  command = plan
  variables {
    # 1.0000005 USD is 1000000.5 micro-USD: the parser's int() would reject it at run time.
    bedrock_caps_usd = { user_hour = 1.0000005, platform_hour = 5, platform_day = 1.50 }
  }
  expect_failures = [var.bedrock_caps_usd]
}

run "the_request_overhead_is_a_setting" {
  command = plan
  assert {
    condition     = aws_lambda_function.parser.environment[0].variables.PARSER_REQUEST_OVERHEAD_TOKENS == "1000"
    error_message = "EB-024 amendment A: the provider's framing allowance reaches the parser as a setting."
  }
}
