# WEB-T02: one or more runs per acceptance criterion. The AWS provider is mocked, so
# these check the configuration Terraform would send, not how Cognito behaves.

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

  # Required by the rest of the module (WEB-T03). Not under test here.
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

# Criterion 1: a user pool, a hosted UI domain, and one public app client limited to
# the authorization code flow with the openid and email scopes.
run "criterion_1_pool_domain_and_public_client" {
  command = plan

  assert {
    condition     = aws_cognito_user_pool.students.name == "froop-dev-students"
    error_message = "The module must create the user pool."
  }
  assert {
    condition     = aws_cognito_user_pool_domain.hosted_ui.domain == "froop-dev-example"
    error_message = "The module must create the hosted UI domain from its variable."
  }
  assert {
    condition     = aws_cognito_user_pool_client.dashboard.generate_secret == false
    error_message = "The dashboard's app client must be public, with no secret."
  }
  assert {
    condition     = aws_cognito_user_pool_client.dashboard.allowed_oauth_flows_user_pool_client == true && aws_cognito_user_pool_client.dashboard.allowed_oauth_flows == toset(["code"])
    error_message = "Only the authorization code flow may be allowed."
  }
  assert {
    condition     = aws_cognito_user_pool_client.dashboard.allowed_oauth_scopes == toset(["openid", "email"])
    error_message = "Only the openid and email scopes may be allowed."
  }
  assert {
    condition     = aws_cognito_user_pool_client.dashboard.supported_identity_providers == toset(["COGNITO"])
    error_message = "Sign-in is through the user pool only."
  }
  assert {
    condition     = aws_cognito_user_pool_client.dashboard.explicit_auth_flows == toset(["ALLOW_REFRESH_TOKEN_AUTH", "ALLOW_USER_SRP_AUTH"])
    error_message = "The plain-password and admin sign-in flows must stay closed."
  }
}

# Criterion 2: sign-up requires a verified email address.
run "criterion_2_verified_email" {
  command = plan

  assert {
    condition     = aws_cognito_user_pool.students.username_attributes == toset(["email"])
    error_message = "Students sign in with their email address."
  }
  assert {
    condition     = aws_cognito_user_pool.students.auto_verified_attributes == toset(["email"])
    error_message = "The email address must be verified."
  }
  assert {
    condition     = aws_cognito_user_pool.students.email_configuration[0].email_sending_account == "COGNITO_DEFAULT"
    error_message = "Verification emails use Cognito's own sender, so sign-up doesn't depend on SES."
  }
}

# Criterion 3: self sign-up is one variable, off by default.
run "criterion_3_self_sign_up_off_by_default" {
  command = plan

  assert {
    condition     = aws_cognito_user_pool.students.admin_create_user_config[0].allow_admin_create_user_only == true
    error_message = "With the variable unset, only an administrator may create accounts."
  }
}

run "criterion_3_self_sign_up_on" {
  command = plan

  variables {
    self_sign_up_enabled = true
  }

  assert {
    condition     = aws_cognito_user_pool.students.admin_create_user_config[0].allow_admin_create_user_only == false
    error_message = "With the variable on, students may create their own accounts."
  }
  assert {
    condition     = aws_cognito_user_pool.students.auto_verified_attributes == toset(["email"])
    error_message = "Email verification stays required when self sign-up is on."
  }
}

# Criterion 4: callback and sign-out URLs come from variables; localhost only when allowed.
run "criterion_4_urls_come_from_variables" {
  command = apply

  variables {
    callback_urls = ["https://a.example.test/", "https://b.example.test/"]
    sign_out_urls = ["https://a.example.test/bye"]
  }

  assert {
    condition     = aws_cognito_user_pool_client.dashboard.callback_urls == toset(["https://d111111abcdef8.cloudfront.net/", "https://a.example.test/", "https://b.example.test/"])
    error_message = "Callback URLs must be the dashboard's own address plus the variable's value, and nothing else."
  }
  assert {
    condition     = aws_cognito_user_pool_client.dashboard.logout_urls == toset(["https://d111111abcdef8.cloudfront.net/", "https://a.example.test/bye"])
    error_message = "Sign-out URLs must be the dashboard's own address plus the variable's value, and nothing else."
  }
}

run "criterion_4_localhost_refused_by_default" {
  command = plan

  variables {
    callback_urls = ["https://dashboard.example.test/", "http://localhost:5173/"]
    sign_out_urls = ["http://localhost:5173/"]
  }

  expect_failures = [var.callback_urls, var.sign_out_urls]
}

run "criterion_4_localhost_allowed_in_dev" {
  command = apply

  variables {
    allow_localhost_urls = true
    callback_urls        = ["https://dashboard.example.test/", "http://localhost:5173/"]
    sign_out_urls        = ["https://dashboard.example.test/", "http://localhost:5173/"]
  }

  assert {
    condition     = contains(aws_cognito_user_pool_client.dashboard.callback_urls, "http://localhost:5173/")
    error_message = "Dev may add localhost."
  }
}

run "criterion_4_plain_http_refused_even_in_dev" {
  command = plan

  variables {
    allow_localhost_urls = true
    callback_urls        = ["http://dashboard.example.test/"]
    sign_out_urls        = ["http://dashboard.example.test/"]
  }

  expect_failures = [var.callback_urls, var.sign_out_urls]
}

run "criterion_4_a_lookalike_host_is_not_localhost" {
  command = plan

  variables {
    allow_localhost_urls = true
    callback_urls        = ["http://localhost.example.test/"]
    sign_out_urls        = ["https://dashboard.example.test/"]
  }

  expect_failures = [var.callback_urls]
}

# Criterion 5: the outputs the API's authorizer and the dashboard's build need.
run "criterion_5_outputs" {
  command = apply

  assert {
    condition     = output.user_pool_id == aws_cognito_user_pool.students.id && output.user_pool_id != ""
    error_message = "The user pool ID must be an output."
  }
  assert {
    condition     = output.user_pool_client_id == aws_cognito_user_pool_client.dashboard.id && output.user_pool_client_id != ""
    error_message = "The app client ID must be an output."
  }
  assert {
    condition     = output.hosted_ui_domain == "froop-dev-example.auth.us-east-1.amazoncognito.com"
    error_message = "The hosted UI domain must be an output, without a scheme."
  }
  assert {
    condition     = output.issuer_url == "https://cognito-idp.us-east-1.amazonaws.com/${aws_cognito_user_pool.students.id}"
    error_message = "The issuer URL must be an output."
  }
}

# The pool holds every student's account, so an apply can't delete it by default.
run "pool_is_protected_from_deletion_by_default" {
  command = plan

  assert {
    condition     = aws_cognito_user_pool.students.deletion_protection == "ACTIVE"
    error_message = "Deletion protection must be on unless it is turned off on purpose."
  }
}
