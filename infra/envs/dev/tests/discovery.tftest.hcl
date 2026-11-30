mock_provider "aws" {
  mock_data "aws_dynamodb_table" {
    defaults = {
      name = "froop-dev"
      arn  = "arn:aws:dynamodb:us-east-1:123456789012:table/froop-dev"
    }
  }
  mock_data "aws_caller_identity" {
    defaults = { account_id = "123456789012" }
  }
}

variables {
  aws_account_id  = "123456789012"
  table_name      = "froop-dev"
  image_uri       = "123456789012.dkr.ecr.us-east-1.amazonaws.com/froop-scraper@sha256:aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"
  alarm_topic_arn = "arn:aws:sns:us-east-1:123456789012:froop-alerts"
}

run "discovery_plan" {
  command = plan
  assert {
    condition     = output.discovery_function_name == "froop-dev-scraper"
    error_message = "The dev composition must expose the expected discovery function."
  }
}
