# OPS-T03: the ops skeleton (mocked provider, no AWS).
mock_provider "aws" {
  mock_data "aws_caller_identity" {
    defaults = { account_id = "123456789012" }
  }
  mock_data "aws_iam_policy_document" {
    defaults = { json = "{}" }
  }
  mock_resource "aws_sns_topic" {
    defaults = { arn = "arn:aws:sns:us-east-1:123456789012:froop-dev-alarms" }
  }
}

run "alarm_topic" {
  command = apply
  assert {
    condition     = aws_sns_topic.alarms.name == "froop-dev-alarms" && output.alarm_topic_arn == aws_sns_topic.alarms.arn
    error_message = "Every module's alarms notify one topic (OPS-I04)."
  }
  assert {
    condition     = length(aws_sns_topic_subscription.email) == 0
    error_message = "No address is subscribed unless tfvars lists it."
  }
}
