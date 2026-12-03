# OPS-T03: the dev environment composes the modules (mocked provider, no AWS).
mock_provider "aws" {
  mock_data "aws_caller_identity" {
    defaults = { account_id = "123456789012" }
  }
  mock_data "aws_region" {
    defaults = { region = "us-east-1", name = "us-east-1" }
  }
  mock_resource "aws_cloudfront_distribution" {
    override_during = plan
    defaults        = { domain_name = "d111111abcdef8.cloudfront.net" }
  }
}

variables {
  aws_account_id = "123456789012"
}

run "data_and_ops_always" {
  command = plan
  assert {
    condition     = output.table_name == "froop-dev" && length(module.app) == 0 && length(module.ingestion) == 0
    error_message = "Without images, only the table, buckets, secret, and alarm topic are planned."
  }
}

run "ingestion_uses_the_shared_table" {
  command = plan
  variables {
    scraper_image_uri = "123456789012.dkr.ecr.us-east-1.amazonaws.com/froop-scraper@sha256:aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"
  }
  assert {
    condition     = length(module.ingestion) == 1 && output.discovery_function_name == "froop-dev-scraper"
    error_message = "The scraper image turns discovery on, against the data module's table."
  }
}

run "app_needs_its_image_and_the_public_key" {
  command = plan
  variables {
    api_image_uri = "123456789012.dkr.ecr.us-east-1.amazonaws.com/froop-api@sha256:bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb"
  }
  assert {
    condition     = length(module.app) == 0
    error_message = "With no committed public key yet (OPS-014), the app module waits."
  }
}

run "app_on" {
  command = plan
  variables {
    api_image_uri           = "123456789012.dkr.ecr.us-east-1.amazonaws.com/froop-api@sha256:bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb"
    signing_public_key_path = "tests/fixtures/test_public_key.pem"
  }
  assert {
    condition     = length(module.app) == 1
    error_message = "The image and the public key turn the app module on, wired to the data and ops modules."
  }
}

run "the_deployed_dashboard_can_post_uploads" {
  command = plan
  variables {
    api_image_uri           = "123456789012.dkr.ecr.us-east-1.amazonaws.com/froop-api@sha256:bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb"
    signing_public_key_path = "tests/fixtures/test_public_key.pem"
  }
  assert {
    condition     = module.data.upload_cors_origins == tolist(["http://localhost:5173", "https://d111111abcdef8.cloudfront.net"])
    error_message = "With the default settings, the uploads bucket allows the deployed dashboard (its CloudFront address) as well as localhost."
  }
  assert {
    condition     = output.dashboard_url == "https://d111111abcdef8.cloudfront.net"
    error_message = "The upload CORS origin is the same address the dashboard is served from."
  }
}

run "without_the_app_uploads_allow_only_the_listed_origins" {
  command = plan
  assert {
    condition     = module.data.upload_cors_origins == tolist(["http://localhost:5173"])
    error_message = "With no app module, the bucket allows only dashboard_origins."
  }
}

run "settings_have_the_agreed_defaults" {
  command = plan
  assert {
    condition     = var.cost_cap_user_per_hour == 1 && var.cost_cap_platform_per_hour == 5 && var.cost_cap_platform_per_day == 1.5 && var.monthly_budget_usd == 50
    error_message = "OPS-002, OPS-009, OPS-010: the caps and the budget are settings with the agreed values."
  }
  assert {
    condition     = var.parser.timeout_seconds == 120 && var.parser.max_retry_attempts == 1 && var.parser.max_output_tokens == 1500
    error_message = "EB-024 and EB-025: the parser's settings."
  }
}

run "only_us_east_1" {
  command = plan
  variables { aws_region = "us-west-2" }
  expect_failures = [var.aws_region]
}
