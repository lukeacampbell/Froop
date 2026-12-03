# WEB-T04: one or more runs per acceptance criterion. The AWS provider is mocked, so
# these check the configuration Terraform would send, not how CloudFront behaves.

mock_provider "aws" {
  mock_data "aws_region" {
    defaults = { region = "us-east-1" }
  }
  # Realistic ARNs, because the provider checks their format even when mocked.
  mock_resource "aws_iam_role" {
    defaults = { arn = "arn:aws:iam::123456789012:role/froop-dev-api" }
  }
  mock_resource "aws_cloudwatch_log_group" {
    defaults = { arn = "arn:aws:logs:us-east-1:123456789012:log-group:/aws/lambda/froop-dev-api" }
  }
  mock_resource "aws_lambda_function" {
    defaults = {
      arn        = "arn:aws:lambda:us-east-1:123456789012:function:froop-dev-api"
      invoke_arn = "arn:aws:apigateway:us-east-1:lambda:path/2015-03-31/functions/arn:aws:lambda:us-east-1:123456789012:function:froop-dev-api/invocations"
    }
  }
  mock_resource "aws_apigatewayv2_api" {
    defaults = {
      execution_arn = "arn:aws:execute-api:us-east-1:123456789012:abc123"
      api_endpoint  = "https://abc123.execute-api.us-east-1.amazonaws.com"
    }
  }
  mock_resource "aws_cognito_user_pool" {
    defaults = {
      id  = "us-east-1_TestPool"
      arn = "arn:aws:cognito-idp:us-east-1:123456789012:userpool/us-east-1_TestPool"
    }
  }
  mock_resource "aws_cloudfront_distribution" {
    defaults = {
      id          = "E2EXAMPLE"
      arn         = "arn:aws:cloudfront::123456789012:distribution/E2EXAMPLE"
      domain_name = "d111111abcdef8.cloudfront.net"
    }
  }
  mock_resource "aws_cloudfront_public_key" {
    defaults = { id = "K2EXAMPLEKEYID" }
  }
  mock_data "aws_cloudfront_cache_policy" {
    defaults = { id = "658327ea-f89d-4fab-a63d-7e88639e58f6" }
  }
}

variables {
  hosted_ui_domain_prefix = "froop-dev-example"
  callback_urls           = ["https://dashboard.example.test/"]
  sign_out_urls           = ["https://dashboard.example.test/"]

  api_image_uri          = "123456789012.dkr.ecr.us-east-1.amazonaws.com/froop-api@sha256:aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"
  cors_allowed_origins   = ["https://dashboard.example.test"]
  table_name             = "froop-dev"
  table_arn              = "arn:aws:dynamodb:us-east-1:123456789012:table/froop-dev"
  uploads_bucket_name    = "froop-dev-uploads"
  uploads_bucket_arn     = "arn:aws:s3:::froop-dev-uploads"
  resumes_bucket_name    = "froop-dev-resumes"
  resumes_bucket_arn     = "arn:aws:s3:::froop-dev-resumes"
  signing_key_secret_arn = "arn:aws:secretsmanager:us-east-1:123456789012:secret:froop-dev-signing-key-AbCdEf"
  alarm_topic_arn        = "arn:aws:sns:us-east-1:123456789012:froop-alerts"

  static_site_bucket_name                 = "froop-dev-site"
  static_site_bucket_arn                  = "arn:aws:s3:::froop-dev-site"
  static_site_bucket_regional_domain_name = "froop-dev-site.s3.us-east-1.amazonaws.com"
  resumes_bucket_regional_domain_name     = "froop-dev-resumes.s3.us-east-1.amazonaws.com"
  signing_public_key_pem                  = "-----BEGIN PUBLIC KEY-----\nMIIBIjANBgkqhkiG9w0BAQEFAAOCAQ8AMIIBCgKCAQEAexample\n-----END PUBLIC KEY-----\n"
}

# Criterion 1: one distribution serves the dashboard and resume/*, and only it can read the buckets.
run "criterion_1_one_distribution_two_private_origins" {
  command = apply

  assert {
    condition     = toset([for o in aws_cloudfront_distribution.dashboard.origin : o.domain_name]) == toset(["froop-dev-site.s3.us-east-1.amazonaws.com", "froop-dev-resumes.s3.us-east-1.amazonaws.com"])
    error_message = "The distribution must have exactly the static-site and resumes buckets as origins."
  }
  assert {
    condition     = alltrue([for o in aws_cloudfront_distribution.dashboard.origin : o.origin_access_control_id == aws_cloudfront_origin_access_control.s3.id])
    error_message = "Both origins must be reached through origin access control."
  }
  assert {
    condition     = aws_cloudfront_origin_access_control.s3.signing_behavior == "always" && aws_cloudfront_origin_access_control.s3.origin_access_control_origin_type == "s3"
    error_message = "CloudFront must sign every request to the buckets."
  }
  assert {
    condition     = aws_cloudfront_distribution.dashboard.default_cache_behavior[0].target_origin_id == "static-site" && aws_cloudfront_distribution.dashboard.default_root_object == "index.html"
    error_message = "By default the distribution serves the dashboard."
  }
  assert {
    condition     = length(aws_cloudfront_distribution.dashboard.ordered_cache_behavior) == 1 && aws_cloudfront_distribution.dashboard.ordered_cache_behavior[0].path_pattern == "resume/*" && aws_cloudfront_distribution.dashboard.ordered_cache_behavior[0].target_origin_id == "resumes"
    error_message = "resume/* must be the only other behavior, served from the resumes bucket."
  }
  assert {
    condition = jsondecode(aws_s3_bucket_policy.static_site.policy).Statement == [{
      Sid       = "CloudFrontReadsTheDashboard"
      Effect    = "Allow"
      Principal = { Service = "cloudfront.amazonaws.com" }
      Action    = "s3:GetObject"
      Resource  = "arn:aws:s3:::froop-dev-site/*"
      Condition = { StringEquals = { "AWS:SourceArn" = "arn:aws:cloudfront::123456789012:distribution/E2EXAMPLE" } }
    }]
    error_message = "Only this distribution may read the static-site bucket, and only read."
  }
  assert {
    condition = jsondecode(aws_s3_bucket_policy.resumes.policy).Statement == [{
      Sid       = "CloudFrontReadsResumes"
      Effect    = "Allow"
      Principal = { Service = "cloudfront.amazonaws.com" }
      Action    = "s3:GetObject"
      Resource  = "arn:aws:s3:::froop-dev-resumes/resume/*"
      Condition = { StringEquals = { "AWS:SourceArn" = "arn:aws:cloudfront::123456789012:distribution/E2EXAMPLE" } }
    }]
    error_message = "Only this distribution may read the resumes bucket, and only under resume/."
  }
  assert {
    condition     = aws_s3_bucket_policy.static_site.bucket == "froop-dev-site" && aws_s3_bucket_policy.resumes.bucket == "froop-dev-resumes"
    error_message = "Each policy must be attached to its own bucket."
  }
}

# Criterion 2: resume/* needs a signed URL. The dashboard's files don't.
run "criterion_2_resumes_need_a_signed_url" {
  command = apply

  assert {
    condition     = aws_cloudfront_distribution.dashboard.ordered_cache_behavior[0].trusted_key_groups == tolist([aws_cloudfront_key_group.signing.id])
    error_message = "resume/* must require a URL signed with the key group's key."
  }
  assert {
    condition     = length(coalesce(aws_cloudfront_distribution.dashboard.default_cache_behavior[0].trusted_key_groups, [])) == 0
    error_message = "The dashboard's own files must not need a signed URL."
  }
  assert {
    condition     = aws_cloudfront_distribution.dashboard.ordered_cache_behavior[0].viewer_protocol_policy == "https-only"
    error_message = "A signed link must never be served over plain http."
  }
  assert {
    condition     = aws_cloudfront_distribution.dashboard.ordered_cache_behavior[0].allowed_methods == toset(["GET", "HEAD"])
    error_message = "Resumes are read-only through CloudFront."
  }
}

# Criterion 3: no rule turns a missing or refused file into index.html.
run "criterion_3_no_error_rewrite" {
  command = plan

  assert {
    condition     = length(aws_cloudfront_distribution.dashboard.custom_error_response) == 0
    error_message = "The distribution must have no custom error response."
  }
}

# Criterion 4: the public half of the signing key is registered; the private half never reaches Terraform.
run "criterion_4_public_key_only" {
  command = apply

  assert {
    condition     = aws_cloudfront_public_key.signing.encoded_key == var.signing_public_key_pem
    error_message = "The public key given to the module must be the one registered."
  }
  assert {
    condition     = aws_cloudfront_key_group.signing.items == toset([aws_cloudfront_public_key.signing.id])
    error_message = "The key group must hold exactly that public key."
  }
}

run "criterion_4_a_private_key_is_refused" {
  command = plan

  variables {
    signing_public_key_pem = "-----BEGIN PRIVATE KEY-----\nMIIEvQIBADANBgkqhkiG9w0BAQEFAASCexample\n-----END PRIVATE KEY-----\n"
  }

  expect_failures = [var.signing_public_key_pem]
}

# Criterion 5: outputs for the callback URLs, the CORS origins, and the publish step.
run "criterion_5_outputs_and_wiring" {
  command = apply

  assert {
    condition     = output.distribution_domain_name == "d111111abcdef8.cloudfront.net" && output.dashboard_url == "https://d111111abcdef8.cloudfront.net"
    error_message = "The distribution's domain must be an output."
  }
  assert {
    condition     = output.distribution_id == "E2EXAMPLE"
    error_message = "The distribution's ID must be an output, for the publish step's invalidation."
  }
  assert {
    condition     = output.cloudfront_key_pair_id == "K2EXAMPLEKEYID"
    error_message = "The public key's ID must be an output, for signing links."
  }
  assert {
    condition     = contains(aws_cognito_user_pool_client.dashboard.callback_urls, "https://d111111abcdef8.cloudfront.net/") && contains(aws_cognito_user_pool_client.dashboard.logout_urls, "https://d111111abcdef8.cloudfront.net/")
    error_message = "The dashboard's address must be a Cognito callback and sign-out URL."
  }
  assert {
    condition     = contains(aws_apigatewayv2_api.http.cors_configuration[0].allow_origins, "https://d111111abcdef8.cloudfront.net")
    error_message = "The dashboard's address must be a CORS origin of the API."
  }
  assert {
    condition     = aws_lambda_function.api.environment[0].variables["CLOUDFRONT_KEY_PAIR_ID"] == "K2EXAMPLEKEYID" && aws_lambda_function.api.environment[0].variables["RESUME_BASE_URL"] == "https://d111111abcdef8.cloudfront.net"
    error_message = "The API Lambda must be told the key pair ID and the address to sign links for."
  }
}

# The dashboard is always served over https, from the cheapest edge locations by default.
run "dashboard_defaults" {
  command = plan

  assert {
    condition     = aws_cloudfront_distribution.dashboard.default_cache_behavior[0].viewer_protocol_policy == "redirect-to-https"
    error_message = "The dashboard must redirect http to https."
  }
  assert {
    condition     = aws_cloudfront_distribution.dashboard.price_class == "PriceClass_100"
    error_message = "The default price class is the cheapest."
  }
}
