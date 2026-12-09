# DEL-T07: plan-only checks with a mocked AWS provider (no account, no credentials).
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

run "functions_and_images" {
  command = plan
  assert {
    condition     = aws_lambda_function.renderer.image_uri != aws_lambda_function.notifier.image_uri
    error_message = "Criterion 1: the Notifier has its own image."
  }
  assert {
    condition     = aws_lambda_function.renderer.environment[0].variables.FIT_LINE_BUDGET == "56" && aws_lambda_function.renderer.environment[0].variables.FIT_MAX_ATTEMPTS == "5"
    error_message = "The calibrated fit settings come from Terraform (OPS-I01)."
  }
  assert {
    condition     = aws_lambda_function.renderer.timeout >= 5 * 20
    error_message = "The Renderer must outlast every fit attempt's compile timeout."
  }
  assert {
    condition     = aws_lambda_function.notifier.environment[0].variables.DIGEST_LINK_TTL_SECONDS == "604800"
    error_message = "Digest links last 7 days (DEL-T06)."
  }
}

run "render_queue_consumer" {
  command = plan
  assert {
    condition     = contains(aws_lambda_event_source_mapping.render.function_response_types, "ReportBatchItemFailures")
    error_message = "Criterion 2: failed records are retried, then reach the DLQ."
  }
  assert {
    condition     = aws_lambda_event_source_mapping.render.event_source_arn == var.render_queue_arn
    error_message = "The Renderer consumes job-discovery-and-matching's render queue."
  }
}

run "schedules" {
  command = plan
  assert {
    condition     = length(aws_scheduler_schedule.digest) == 2
    error_message = "Criterion 2: two digest schedules."
  }
  assert {
    condition     = aws_scheduler_schedule.digest["digest-hourly"].schedule_expression == "cron(0 * * * ? *)" && aws_scheduler_schedule.digest["digest-daily"].schedule_expression == "cron(0 13 * * ? *)"
    error_message = "Hourly at minute 0 and daily at 13:00 UTC (DEL-020)."
  }
  assert {
    condition     = alltrue([for s in aws_scheduler_schedule.digest : s.state == "DISABLED" && s.schedule_expression_timezone == "UTC"])
    error_message = "New environments start with digests off, in UTC."
  }
  assert {
    condition     = jsondecode(aws_scheduler_schedule.digest["digest-daily"].target[0].input).scheduledTime == "<aws.scheduler.scheduled-time>"
    error_message = "Each run is told which window it serves (DEL-026)."
  }
  assert {
    # Scheduler substitutes the placeholder only when it appears literally, not unicode-escaped.
    condition     = strcontains(aws_scheduler_schedule.digest["digest-daily"].target[0].input, "\"<aws.scheduler.scheduled-time>\"") && !strcontains(aws_scheduler_schedule.digest["digest-daily"].target[0].input, "\\u003c")
    error_message = "The schedule input must carry <aws.scheduler.scheduled-time> unescaped, or Scheduler never fills it in."
  }
}

run "schedules_can_be_enabled" {
  command = plan
  variables { schedules_enabled = true }
  assert {
    condition     = alltrue([for s in aws_scheduler_schedule.digest : s.state == "ENABLED"])
    error_message = "schedules_enabled turns both digests on."
  }
}

run "least_privilege" {
  command = apply
  assert {
    condition     = !strcontains(aws_iam_role_policy.renderer.policy, "secretsmanager") && !strcontains(aws_iam_role_policy.renderer.policy, "ses:")
    error_message = "Criterion 3: the Renderer can't read the signing key or send email (OPS-I03)."
  }
  assert {
    condition     = strcontains(aws_iam_role_policy.renderer.policy, "lambda:InvokeFunction") && strcontains(aws_iam_role_policy.renderer.policy, "arn:aws:s3:::froop-dev-resumes/resume/*")
    error_message = "Criterion 3: the Renderer writes resume/ and invokes the Notifier (DEL-021)."
  }
  assert {
    condition     = !strcontains(aws_iam_role_policy.renderer.policy, "s3:DeleteObject") && !strcontains(aws_iam_role_policy.notifier.policy, "s3:PutObject")
    error_message = "Resumes are never deleted or overwritten by delivery (DEL-007, DEL-009)."
  }
  assert {
    condition     = strcontains(aws_iam_role_policy.notifier.policy, var.signing_key_secret_arn) && strcontains(aws_iam_role_policy.notifier.policy, "index/GSI2") && strcontains(aws_iam_role_policy.notifier.policy, "ses:FromAddress")
    error_message = "Criterion 4: the Notifier reads the key, queries GSI2, and sends only as the one sender."
  }
  assert {
    condition = one([for st in jsondecode(aws_iam_role_policy.notifier.policy).Statement : st if try(st.Sid, "") == "ClaimADigestWindow"]) == {
      Sid       = "ClaimADigestWindow", Effect = "Allow", Action = ["dynamodb:PutItem"], Resource = var.table_arn
      Condition = { "ForAllValues:StringLike" = { "dynamodb:LeadingKeys" = ["USER#*"] } }
    }
    error_message = "DEL-027: the Notifier creates DigestSend items, on students' keys only."
  }
}

run "alarms" {
  command = apply
  assert {
    condition     = aws_cloudwatch_metric_alarm.render_dlq.dimensions.QueueName == "froop-dev-render-dlq"
    error_message = "Criterion 5: render DLQ depth."
  }
  assert {
    condition     = aws_cloudwatch_metric_alarm.errors["renderer"].metric_name == "Errors" && aws_cloudwatch_metric_alarm.ses_bounces.metric_name == "Bounce"
    error_message = "Criterion 5: Renderer errors and SES bounces."
  }
}

run "mutable_tags_are_rejected" {
  command = plan
  variables { renderer_image_uri = "123456789012.dkr.ecr.us-east-1.amazonaws.com/froop-renderer:latest" }
  expect_failures = [var.renderer_image_uri]
}

# Luke Campbell's PR #27 review: the render queue's visibility timeout is checked.
run "render_queue_visibility_is_six_times_the_renderer_timeout" {
  command = plan
  assert {
    condition     = 6 * aws_lambda_function.renderer.timeout == 960
    error_message = "With the default settings the Renderer times out at 160 s, so the queue needs 960 s."
  }
}

run "a_render_queue_with_a_short_visibility_timeout_is_refused" {
  command = plan
  variables {
    render_queue_visibility_timeout_seconds = 959
  }
  expect_failures = [aws_lambda_event_source_mapping.render]
}

# OPS-T03 criterion 3: log retention is a setting, not 14 in code (OPS-015).
run "log_retention_is_a_setting" {
  command = plan
  variables {
    log_retention_days = 30
  }
  assert {
    condition = alltrue([
      aws_cloudwatch_log_group.parser.retention_in_days == 30,
      aws_cloudwatch_log_group.renderer.retention_in_days == 30,
      aws_cloudwatch_log_group.notifier.retention_in_days == 30,
    ])
    error_message = "All three resumes log groups follow log_retention_days."
  }
}

run "log_retention_defaults_to_14_days" {
  command = plan
  assert {
    condition     = aws_cloudwatch_log_group.renderer.retention_in_days == 14
    error_message = "OPS-015's default is 14 days."
  }
}
