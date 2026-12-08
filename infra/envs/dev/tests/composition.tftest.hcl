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
    api_image_uri           = "123456789012.dkr.ecr.us-east-1.amazonaws.com/froop-api@sha256:bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb"
    signing_public_key_path = "no-such-key.pem"
  }
  assert {
    condition     = length(module.app) == 0
    error_message = "Without the public key file (OPS-014), the app module waits."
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
  assert {
    condition     = var.matcher_ranker == "bedrock"
    error_message = "JDM-T14 criterion 1: matcher_ranker must default to bedrock."
  }
}

run "reject_invalid_matcher_ranker" {
  command = plan
  variables {
    matcher_ranker = "external"
  }
  expect_failures = [var.matcher_ranker]
}

run "only_us_east_1" {
  command = plan
  variables { aws_region = "us-west-2" }
  expect_failures = [var.aws_region]
}

# The caps are dollars in the settings and whole micro-USD for the budget package (Luke Campbell's PR #37 review).
run "caps_convert_from_dollars_to_micro_usd" {
  command = plan
  assert {
    condition     = output.bedrock_caps_micro_usd == { user_hour = 1000000, platform_hour = 5000000, platform_day = 1500000 }
    error_message = "The default caps ($1, $5, $1.50) are 1,000,000, 5,000,000, and 1,500,000 micro-USD."
  }
  assert {
    condition     = local.bedrock_caps_usd == { user_hour = 1, platform_hour = 5, platform_day = 1.5 }
    error_message = "Modules get the caps in dollars, in the resumes module's bedrock_caps_usd shape."
  }
}

run "a_changed_cap_converts_exactly" {
  command = plan
  variables {
    cost_cap_user_per_hour    = 0.25
    cost_cap_platform_per_day = 0.000001
  }
  assert {
    condition     = output.bedrock_caps_micro_usd.user_hour == 250000 && output.bedrock_caps_micro_usd.platform_day == 1
    error_message = "$0.25 is 250,000 micro-USD, and $0.000001 is 1."
  }
}

run "a_cap_finer_than_a_micro_dollar_is_rejected" {
  command = plan
  variables { cost_cap_platform_per_hour = 0.0000005 }
  expect_failures = [var.cost_cap_platform_per_hour]
}

run "a_negative_cap_is_rejected" {
  command = plan
  variables { cost_cap_user_per_hour = -1 }
  expect_failures = [var.cost_cap_user_per_hour]
}

# OPS-T03 criterion 1 (resumes): composed once everything it needs exists. The render queue comes
# from the ingestion module (OPS-Q14, JDM-T10).
run "resumes_wait_without_images" {
  command = plan
  variables {
    api_image_uri           = "123456789012.dkr.ecr.us-east-1.amazonaws.com/froop-api@sha256:bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb"
    signing_public_key_path = "tests/fixtures/test_public_key.pem"
  }
  assert {
    condition     = length(module.app) == 1 && length(module.resumes) == 0
    error_message = "With the app but no parser, Renderer, or Notifier image, the resumes module waits."
  }
}

run "resumes_wait_for_the_render_queue" {
  command = plan
  variables {
    api_image_uri           = "123456789012.dkr.ecr.us-east-1.amazonaws.com/froop-api@sha256:bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb"
    signing_public_key_path = "tests/fixtures/test_public_key.pem"
    parser_image_uri        = "123456789012.dkr.ecr.us-east-1.amazonaws.com/froop-parser@sha256:cccccccccccccccccccccccccccccccccccccccccccccccccccccccccccccccc"
    renderer_image_uri      = "123456789012.dkr.ecr.us-east-1.amazonaws.com/froop-renderer@sha256:aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"
    notifier_image_uri      = "123456789012.dkr.ecr.us-east-1.amazonaws.com/froop-notifier@sha256:dddddddddddddddddddddddddddddddddddddddddddddddddddddddddddddddd"
    ses_sender_address      = "froop@example.com"
  }
  assert {
    condition     = length(module.resumes) == 0
    error_message = "The render queue is JDM-T10's. Without it, the resumes module waits rather than guessing a queue."
  }
}

run "resumes_on" {
  command = plan
  variables {
    api_image_uri           = "123456789012.dkr.ecr.us-east-1.amazonaws.com/froop-api@sha256:bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb"
    signing_public_key_path = "tests/fixtures/test_public_key.pem"
    scraper_image_uri       = "123456789012.dkr.ecr.us-east-1.amazonaws.com/froop-scraper@sha256:aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"
    matcher_image_uri       = "123456789012.dkr.ecr.us-east-1.amazonaws.com/froop-matcher@sha256:eeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeee"
    parser_image_uri        = "123456789012.dkr.ecr.us-east-1.amazonaws.com/froop-parser@sha256:cccccccccccccccccccccccccccccccccccccccccccccccccccccccccccccccc"
    renderer_image_uri      = "123456789012.dkr.ecr.us-east-1.amazonaws.com/froop-renderer@sha256:aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"
    notifier_image_uri      = "123456789012.dkr.ecr.us-east-1.amazonaws.com/froop-notifier@sha256:dddddddddddddddddddddddddddddddddddddddddddddddddddddddddddddddd"
    ses_sender_address      = "froop@example.com"
    log_retention_days      = 30
  }
  assert {
    condition = (
      length(module.resumes) == 1 &&
      output.parser_function_name == "froop-dev-parser" &&
      output.renderer_function_name == "froop-dev-renderer" &&
      output.notifier_function_name == "froop-dev-notifier" &&
      output.matcher_function_name == "froop-dev-matcher" &&
      output.render_dead_letter_queue_name == "froop-dev-render-dlq" &&
      output.render_queue_visibility_timeout_seconds == 960
    )
    error_message = "All images, the app module, the sender, and the ingestion render queue turn resumes and Matcher on cleanly."
  }
}

# A tfvars written before request_overhead_tokens existed still plans: the field defaults to 1000.
run "an_older_complete_parser_override_still_plans" {
  command = plan
  variables {
    api_image_uri           = "123456789012.dkr.ecr.us-east-1.amazonaws.com/froop-api@sha256:bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb"
    signing_public_key_path = "tests/fixtures/test_public_key.pem"
    scraper_image_uri       = "123456789012.dkr.ecr.us-east-1.amazonaws.com/froop-scraper@sha256:aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"
    parser_image_uri        = "123456789012.dkr.ecr.us-east-1.amazonaws.com/froop-parser@sha256:cccccccccccccccccccccccccccccccccccccccccccccccccccccccccccccccc"
    renderer_image_uri      = "123456789012.dkr.ecr.us-east-1.amazonaws.com/froop-renderer@sha256:aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"
    notifier_image_uri      = "123456789012.dkr.ecr.us-east-1.amazonaws.com/froop-notifier@sha256:dddddddddddddddddddddddddddddddddddddddddddddddddddddddddddddddd"
    ses_sender_address      = "froop@example.com"
    parser = {
      timeout_seconds         = 90, memory_mb = 1024, max_retry_attempts = 1, time_limit_seconds = 10,
      pending_timeout_seconds = 600, max_leftover_sections = 3, max_section_chars = 6000,
      max_output_tokens       = 1500, bedrock_timeout_seconds = 20
    }
  }
  assert {
    condition     = var.parser.request_overhead_tokens == 1000 && var.parser.memory_mb == 1024 && length(module.resumes) == 1
    error_message = "An old-shaped parser override must plan, with request_overhead_tokens defaulting to 1000."
  }
}
