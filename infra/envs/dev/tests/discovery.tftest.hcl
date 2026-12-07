mock_provider "aws" {
  mock_data "aws_caller_identity" {
    defaults = { account_id = "123456789012" }
  }
  mock_data "aws_region" {
    defaults = { region = "us-east-1", name = "us-east-1" }
  }
}

variables {
  aws_account_id    = "123456789012"
  scraper_image_uri = "123456789012.dkr.ecr.us-east-1.amazonaws.com/froop-scraper@sha256:aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"
}

run "discovery_plan" {
  command = plan
  assert {
    condition     = output.discovery_function_name == "froop-dev-scraper"
    error_message = "The dev composition must expose the expected discovery function."
  }
}
