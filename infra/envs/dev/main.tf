# OPS-T03: the dev environment (OPS-013: the only one deployed). It composes every
# module from one state (froop/dev/terraform.tfstate, OPS-001):
#   data, ops        always
#   app              once the API image and the signing key's public half exist
#   ingestion        once the scraper image exists (JDM-T12)
#   resumes          once the parser, Renderer, and Notifier images, the SES sender, the app module,
#                    and the render queue exist (the ingestion module supplies the queue under OPS-Q14)
# Deploys go through CI only (OPS-T11 criterion 4); see infra/bootstrap/README.md.
terraform {
  required_version = ">= 1.10, < 2.0"
  backend "s3" {}
  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = "~> 6.0"
    }
  }
}

provider "aws" {
  region              = var.aws_region
  allowed_account_ids = [var.aws_account_id]
  default_tags { tags = { Project = "Froop", Environment = "dev" } }
}

locals {
  signing_public_key_pem = fileexists(var.signing_public_key_path) ? file(var.signing_public_key_path) : null
  app_enabled            = var.api_image_uri != null && local.signing_public_key_pem != null

  # Bedrock spend caps (OPS-002, OPS-010). The settings are US dollars. Modules that call
  # Bedrock take them in this shape (the resumes module's bedrock_caps_usd), and the budget
  # package (JDM-T05) counts whole micro-USD, so the conversion is written out once, here.
  bedrock_caps_usd = {
    user_hour     = var.cost_cap_user_per_hour
    platform_hour = var.cost_cap_platform_per_hour
    platform_day  = var.cost_cap_platform_per_day
  }
  bedrock_caps_micro_usd = { for name, usd in local.bedrock_caps_usd : name => floor(usd * 1000000) }

  # The resumes module (EB-T07, DEL-T07) is one set of functions that need each other: the
  # Renderer's queue and the Notifier's links need the app module's CloudFront distribution and the
  # render queue. All of its inputs must exist before it's planned, so a half-ready environment
  # plans none of it, and never deletes it later (scripts/check_plan.py).
  resumes_enabled = alltrue([
    var.parser_image_uri != null,
    var.renderer_image_uri != null,
    var.notifier_image_uri != null,
    var.ses_sender_address != null,
    var.scraper_image_uri != null,
    local.app_enabled,
  ])
}

module "data" {
  source                       = "../../modules/data"
  name_prefix                  = var.name_prefix
  table_name                   = var.table_name
  table_deletion_protection    = var.table_deletion_protection
  table_point_in_time_recovery = var.table_point_in_time_recovery
  # The deployed dashboard posts uploads too, from the app module's CloudFront address.
  # Only the bucket's CORS rule reads it, and the distribution doesn't depend on that rule.
  upload_cors_origins = concat(var.dashboard_origins, local.app_enabled ? [module.app[0].dashboard_url] : [])
}

module "ops" {
  source                = "../../modules/ops"
  name_prefix           = var.name_prefix
  alarm_email_addresses = var.alarm_email_addresses
  monthly_budget_usd    = var.monthly_budget_usd
  budget_alert_percents = var.budget_alert_percents
  bedrock_caps_micro_usd = {
    platform_hour = local.bedrock_caps_micro_usd.platform_hour
    platform_day  = local.bedrock_caps_micro_usd.platform_day
  }
}

module "app" {
  source                                  = "../../modules/app"
  count                                   = local.app_enabled ? 1 : 0
  name_prefix                             = var.name_prefix
  hosted_ui_domain_prefix                 = var.hosted_ui_domain_prefix
  self_sign_up_enabled                    = var.self_sign_up_enabled
  allow_localhost_urls                    = var.allow_localhost_urls
  callback_urls                           = var.callback_urls
  sign_out_urls                           = var.sign_out_urls
  api_image_uri                           = var.api_image_uri
  cors_allowed_origins                    = var.dashboard_origins
  api_throttle_rate                       = var.api_throttle_rate
  api_throttle_burst                      = var.api_throttle_burst
  table_name                              = module.data.table_name
  table_arn                               = module.data.table_arn
  uploads_bucket_name                     = module.data.uploads_bucket_name
  uploads_bucket_arn                      = module.data.uploads_bucket_arn
  resumes_bucket_name                     = module.data.resumes_bucket_name
  resumes_bucket_arn                      = module.data.resumes_bucket_arn
  resumes_bucket_regional_domain_name     = module.data.resumes_bucket_regional_domain_name
  static_site_bucket_name                 = module.data.static_site_bucket_name
  static_site_bucket_arn                  = module.data.static_site_bucket_arn
  static_site_bucket_regional_domain_name = module.data.static_site_bucket_regional_domain_name
  signing_key_secret_arn                  = module.data.signing_key_secret_arn
  signing_public_key_pem                  = local.signing_public_key_pem
  alarm_topic_arn                         = module.ops.alarm_topic_arn
  permissions_boundary_arn                = var.permissions_boundary_arn
  log_retention_days                      = var.log_retention_days
  # OPS-Q16: regeneration requests reach the Matcher at once (WEB-T10 send marker); null until ingestion is on.
  match_queue_url = try(module.ingestion[0].match_queue_url, null)
  match_queue_arn = try(module.ingestion[0].match_queue_arn, null)
}

module "ingestion" {
  source                     = "../../modules/ingestion"
  count                      = var.scraper_image_uri != null ? 1 : 0
  name_prefix                = var.name_prefix
  table_name                 = module.data.table_name
  table_arn                  = module.data.table_arn
  image_uri                  = var.scraper_image_uri
  alarm_topic_arn            = module.ops.alarm_topic_arn
  permissions_boundary_arn   = var.permissions_boundary_arn
  discovery_lease_seconds    = var.discovery_lease_seconds
  discovery_interval_seconds = var.discovery_interval_seconds
  log_retention_days         = var.log_retention_days
  schedule_enabled           = var.schedule_enabled

  renderer_timeout_seconds        = var.fit.max_attempts * var.render_compile_timeout_seconds + 60
  matcher_image_uri               = var.matcher_image_uri
  matcher_ranker                  = var.matcher_ranker
  bedrock_model_matcher           = var.bedrock_model_matcher
  bedrock_pricing_version         = var.bedrock_pricing_version
  bedrock_pricing                 = var.bedrock_pricing
  bedrock_caps_usd                = local.bedrock_caps_usd
  matcher_lease_seconds           = var.matcher_lease_seconds
  matcher_max_attempts            = var.matcher_max_attempts
  matcher_max_input_tokens        = var.matcher_max_input_tokens
  matcher_max_output_tokens       = var.matcher_max_output_tokens
  matcher_bedrock_timeout_seconds = var.matcher_bedrock_timeout_seconds
  matcher_recovery_lease_seconds  = var.matcher_recovery_lease_seconds
  matcher_recovery_page_size      = var.matcher_recovery_page_size
  matcher_recovery_max_pages      = var.matcher_recovery_max_pages
  matcher_recovery_reserve_ms     = var.matcher_recovery_reserve_ms
}

module "resumes" {
  source                   = "../../modules/resumes"
  count                    = local.resumes_enabled ? 1 : 0
  name_prefix              = var.name_prefix
  table_name               = module.data.table_name
  table_arn                = module.data.table_arn
  uploads_bucket_name      = module.data.uploads_bucket_name
  uploads_bucket_arn       = module.data.uploads_bucket_arn
  resumes_bucket_name      = module.data.resumes_bucket_name
  resumes_bucket_arn       = module.data.resumes_bucket_arn
  signing_key_secret_arn   = module.data.signing_key_secret_arn
  alarm_topic_arn          = module.ops.alarm_topic_arn
  permissions_boundary_arn = var.permissions_boundary_arn
  log_retention_days       = var.log_retention_days

  parser_image_uri   = var.parser_image_uri
  renderer_image_uri = var.renderer_image_uri
  notifier_image_uri = var.notifier_image_uri

  # The Notifier signs resume links for the app module's distribution, with its key pair (OPS-014).
  cloudfront_key_pair_id = one(module.app[*].cloudfront_key_pair_id)
  resume_link_domain     = one(module.app[*].distribution_domain_name)

  # OPS-Q14: the ingestion module owns the render queue and exports its delivery settings.
  render_queue_arn                        = try(module.ingestion[0].render_queue_arn, null)
  render_dead_letter_queue_name           = try(module.ingestion[0].render_dead_letter_queue_name, null)
  render_queue_visibility_timeout_seconds = try(module.ingestion[0].render_queue_visibility_timeout_seconds, null)

  ses_sender_address             = var.ses_sender_address
  bedrock_model_parser_leftovers = var.bedrock_model_parser_leftovers
  bedrock_pricing                = var.bedrock_pricing
  bedrock_pricing_version        = var.bedrock_pricing_version
  bedrock_caps_usd               = local.bedrock_caps_usd
  parser                         = var.parser

  schedules_enabled              = var.digest_schedules_enabled
  digest_link_ttl_seconds        = var.digest_link_ttl_seconds
  render_compile_timeout_seconds = var.render_compile_timeout_seconds
  fit                            = var.fit
  render_max_concurrency         = var.render_max_concurrency
}
