# WEB-T03: one or more runs per acceptance criterion. The AWS provider is mocked, so
# these check the configuration Terraform would send, not how API Gateway behaves.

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

# Criterion 1: an HTTP API with a JWT authorizer for the user pool and the dashboard's client.
run "criterion_1_jwt_authorizer" {
  command = apply

  assert {
    condition     = aws_apigatewayv2_api.http.protocol_type == "HTTP"
    error_message = "The API must be an HTTP API."
  }
  assert {
    condition     = aws_apigatewayv2_authorizer.jwt.authorizer_type == "JWT"
    error_message = "The authorizer must be a JWT authorizer."
  }
  assert {
    condition     = aws_apigatewayv2_authorizer.jwt.identity_sources == toset(["$request.header.Authorization"])
    error_message = "The token is read from the Authorization header only."
  }
  assert {
    condition     = aws_apigatewayv2_authorizer.jwt.jwt_configuration[0].issuer == "https://cognito-idp.us-east-1.amazonaws.com/${aws_cognito_user_pool.students.id}"
    error_message = "Only tokens issued by this module's user pool are accepted."
  }
  assert {
    condition     = aws_apigatewayv2_authorizer.jwt.jwt_configuration[0].audience == toset([aws_cognito_user_pool_client.dashboard.id])
    error_message = "Only tokens issued for the dashboard's app client are accepted."
  }
  assert {
    condition     = aws_apigatewayv2_route.signed_in.authorization_scopes == toset(["openid"])
    error_message = "Signed-in routes require a scope, which an ID token doesn't carry, so only access tokens pass."
  }
}

# Criterion 2: GET /health is the only route that returns anything without the authorizer.
# The browser's OPTIONS preflight is also let through, because it can't carry a token.
run "criterion_2_only_health_is_open" {
  command = apply

  assert {
    condition     = aws_apigatewayv2_route.health.route_key == "GET /health" && aws_apigatewayv2_route.health.authorization_type == "NONE"
    error_message = "GET /health must need no sign-in."
  }
  assert {
    condition     = aws_apigatewayv2_route.preflight.route_key == "OPTIONS /{proxy+}" && aws_apigatewayv2_route.preflight.authorization_type == "NONE"
    error_message = "A browser's preflight carries no token, so OPTIONS must not go through the authorizer."
  }
  assert {
    condition     = aws_apigatewayv2_route.signed_in.route_key == "$default" && aws_apigatewayv2_route.signed_in.authorization_type == "JWT"
    error_message = "Every other request must go through the JWT authorizer."
  }
  assert {
    condition     = aws_apigatewayv2_route.signed_in.authorizer_id == aws_apigatewayv2_authorizer.jwt.id
    error_message = "The catch-all route must use this module's authorizer."
  }
  assert {
    condition     = aws_apigatewayv2_integration.api.integration_type == "AWS_PROXY" && aws_apigatewayv2_integration.api.payload_format_version == "2.0"
    error_message = "Both routes call the API Lambda with the 2.0 payload the API code expects (WEB-T01)."
  }
}

# Criterion 3: the api image, a 10-second timeout, and 512 MB, both variables.
run "criterion_3_lambda_defaults" {
  command = apply

  assert {
    condition     = aws_lambda_function.api.package_type == "Image" && aws_lambda_function.api.image_uri == var.api_image_uri
    error_message = "The API Lambda must run from the api image it is given."
  }
  assert {
    condition     = aws_lambda_function.api.timeout == 10 && aws_lambda_function.api.memory_size == 512
    error_message = "The defaults are a 10-second timeout and 512 MB."
  }
  assert {
    condition = aws_lambda_function.api.environment[0].variables == tomap({
      TABLE_NAME             = "froop-dev"
      USER_POOL_ID           = "us-east-1_TestPool"
      UPLOADS_BUCKET         = "froop-dev-uploads"
      RESUMES_BUCKET         = "froop-dev-resumes"
      SIGNING_KEY_SECRET_ARN = "arn:aws:secretsmanager:us-east-1:123456789012:secret:froop-dev-signing-key-AbCdEf"
      CLOUDFRONT_KEY_PAIR_ID = "K2EXAMPLEKEYID"
      RESUME_BASE_URL        = "https://d111111abcdef8.cloudfront.net"
    })
    error_message = "Configuration reaches the Lambda as environment variables, and nothing else is set (OPS-I01)."
  }
}

run "criterion_3_timeout_and_memory_are_variables" {
  command = plan

  variables {
    api_timeout_seconds = 20
    api_memory_mb       = 1024
  }

  assert {
    condition     = aws_lambda_function.api.timeout == 20 && aws_lambda_function.api.memory_size == 1024
    error_message = "Timeout and memory must follow their variables."
  }
}

run "criterion_3_timeout_must_stay_under_api_gateways" {
  command = plan

  variables {
    api_timeout_seconds = 30
  }

  expect_failures = [var.api_timeout_seconds]
}

run "criterion_3_image_must_be_a_digest" {
  command = plan

  variables {
    api_image_uri = "123456789012.dkr.ecr.us-east-1.amazonaws.com/froop-api:latest"
  }

  expect_failures = [var.api_image_uri]
}

# Criterion 4: CORS allows only the listed origins, and the Idempotency-Key header.
run "criterion_4_cors" {
  command = apply

  variables {
    cors_allowed_origins = ["https://dashboard.example.test", "https://other.example.test"]
  }

  assert {
    condition     = aws_apigatewayv2_api.http.cors_configuration[0].allow_origins == toset(["https://d111111abcdef8.cloudfront.net", "https://dashboard.example.test", "https://other.example.test"])
    error_message = "Allowed origins must be the dashboard's own address plus the variable's value, and nothing else."
  }
  assert {
    condition     = contains(aws_apigatewayv2_api.http.cors_configuration[0].allow_headers, "idempotency-key") && contains(aws_apigatewayv2_api.http.cors_configuration[0].allow_headers, "authorization")
    error_message = "The browser must be allowed to send the Authorization and Idempotency-Key headers."
  }
  assert {
    condition     = aws_apigatewayv2_api.http.cors_configuration[0].allow_methods == toset(["GET", "PUT", "POST", "DELETE"])
    error_message = "Only the methods WEB-001 uses are allowed."
  }
}

run "criterion_4_wildcard_origin_refused" {
  command = plan

  variables {
    cors_allowed_origins = ["*"]
  }

  expect_failures = [var.cors_allowed_origins]
}

run "criterion_4_localhost_origin_refused_by_default" {
  command = plan

  variables {
    cors_allowed_origins = ["https://dashboard.example.test", "http://localhost:5173"]
  }

  expect_failures = [var.cors_allowed_origins]
}

run "criterion_4_localhost_origin_allowed_in_dev" {
  command = apply

  variables {
    allow_localhost_urls = true
    cors_allowed_origins = ["https://dashboard.example.test", "http://localhost:5173"]
  }

  assert {
    condition     = contains(aws_apigatewayv2_api.http.cors_configuration[0].allow_origins, "http://localhost:5173")
    error_message = "Dev may add localhost, so the dashboard can run locally against the dev API."
  }
}

run "criterion_4_origin_with_a_path_refused" {
  command = plan

  variables {
    cors_allowed_origins = ["https://dashboard.example.test/app"]
  }

  expect_failures = [var.cors_allowed_origins]
}

# Criterion 5: the role grants only what the Requirements Intake row lists, on named resources.
run "criterion_5_least_privilege" {
  command = apply

  assert {
    condition     = alltrue([for s in jsondecode(aws_iam_role_policy.api.policy).Statement : s.Effect == "Allow" && s.Resource != "*" && !contains(flatten([s.Resource]), "*")])
    error_message = "No statement may apply to every resource."
  }
  assert {
    condition     = alltrue([for s in jsondecode(aws_iam_role_policy.api.policy).Statement : alltrue([for a in flatten([s.Action]) : !strcontains(a, "*")])])
    error_message = "No statement may use a wildcard action."
  }
  assert {
    condition = toset([for s in jsondecode(aws_iam_role_policy.api.policy).Statement : s.Sid]) == toset([
      "WriteItsOwnLogs", "StudentItems", "ReadTheCatalogSource", "UploadedResumes",
      "ListUploadedResumes", "ListResumes", "ReadAStudentsEmail", "ReadTheSigningKey",
    ])
    error_message = "The policy must hold exactly the statements the intake row calls for."
  }
  assert {
    condition     = alltrue([for s in jsondecode(aws_iam_role_policy.api.policy).Statement : contains(keys(s), "Condition") if startswith(flatten([s.Action])[0], "dynamodb:")])
    error_message = "Every table statement must be limited by partition key."
  }
  assert {
    condition     = one([for s in jsondecode(aws_iam_role_policy.api.policy).Statement : s.Condition["ForAllValues:StringLike"]["dynamodb:LeadingKeys"] if s.Sid == "StudentItems"]) == ["USER#*"]
    error_message = "The API may write only under a student's own partition."
  }
  assert {
    condition     = one([for s in jsondecode(aws_iam_role_policy.api.policy).Statement : s.Action if s.Sid == "ReadTheCatalogSource"]) == ["dynamodb:GetItem", "dynamodb:Query"]
    error_message = "The catalog source is read-only for the API."
  }
  assert {
    condition     = one([for s in jsondecode(aws_iam_role_policy.api.policy).Statement : s.Resource if s.Sid == "UploadedResumes"]) == "arn:aws:s3:::froop-dev-uploads/uploads/*"
    error_message = "The API may write and delete only under uploads/."
  }
  assert {
    condition     = alltrue([for s in jsondecode(aws_iam_role_policy.api.policy).Statement : !contains(flatten([s.Action]), "s3:GetObject")])
    error_message = "The API never reads resume PDFs or uploads directly; PDFs are served through CloudFront."
  }
  assert {
    condition     = one([for s in jsondecode(aws_iam_role_policy.api.policy).Statement : s.Resource if s.Sid == "ReadTheSigningKey"]) == var.signing_key_secret_arn
    error_message = "The API may read only the signing-key secret."
  }
  assert {
    condition     = one([for s in jsondecode(aws_iam_role_policy.api.policy).Statement : s if s.Sid == "ReadAStudentsEmail"]) == { Sid = "ReadAStudentsEmail", Effect = "Allow", Action = "cognito-idp:AdminGetUser", Resource = "arn:aws:cognito-idp:us-east-1:123456789012:userpool/us-east-1_TestPool" }
    error_message = "The API may look up a user in this module's user pool only, and do nothing else there."
  }
  assert {
    condition     = jsondecode(aws_iam_role.api.assume_role_policy).Statement[0].Principal.Service == "lambda.amazonaws.com"
    error_message = "Only Lambda may assume the API's role."
  }
}

run "criterion_5_queue_permission_only_when_a_queue_is_given" {
  command = apply

  variables {
    match_queue_arn = "arn:aws:sqs:us-east-1:123456789012:froop-dev-match"
    match_queue_url = "https://sqs.us-east-1.amazonaws.com/123456789012/froop-dev-match"
  }

  assert {
    condition     = one([for s in jsondecode(aws_iam_role_policy.api.policy).Statement : s if s.Sid == "SendRegenerationWork"]).Resource == "arn:aws:sqs:us-east-1:123456789012:froop-dev-match"
    error_message = "With a match queue, the API may send to that queue only."
  }
  assert {
    condition     = aws_lambda_function.api.environment[0].variables["MATCH_QUEUE_URL"] == "https://sqs.us-east-1.amazonaws.com/123456789012/froop-dev-match"
    error_message = "The queue's URL must reach the Lambda."
  }
}

# Criterion 6: alarms on 5xx, Lambda errors, and latency go to the team's topic.
run "criterion_6_alarms" {
  command = plan

  assert {
    condition     = aws_cloudwatch_metric_alarm.api_5xx.namespace == "AWS/ApiGateway" && aws_cloudwatch_metric_alarm.api_5xx.metric_name == "5xx"
    error_message = "There must be an alarm on API 5xx responses."
  }
  assert {
    condition     = aws_cloudwatch_metric_alarm.api_lambda_errors.namespace == "AWS/Lambda" && aws_cloudwatch_metric_alarm.api_lambda_errors.metric_name == "Errors"
    error_message = "There must be an alarm on API Lambda errors."
  }
  assert {
    condition     = aws_cloudwatch_metric_alarm.api_latency.metric_name == "Latency" && aws_cloudwatch_metric_alarm.api_latency.extended_statistic == "p95" && aws_cloudwatch_metric_alarm.api_latency.threshold == 3000
    error_message = "There must be an alarm on the API's p95 latency."
  }
  assert {
    condition = alltrue([
      for alarm in [aws_cloudwatch_metric_alarm.api_5xx, aws_cloudwatch_metric_alarm.api_lambda_errors, aws_cloudwatch_metric_alarm.api_latency] :
      alarm.alarm_actions == toset(["arn:aws:sns:us-east-1:123456789012:froop-alerts"])
    ])
    error_message = "Every alarm must notify the team's alarm topic."
  }
}

# OPS-015: throttling and log retention.
run "platform_defaults" {
  command = plan

  assert {
    condition     = aws_apigatewayv2_stage.default.default_route_settings[0].throttling_rate_limit == 10 && aws_apigatewayv2_stage.default.default_route_settings[0].throttling_burst_limit == 20
    error_message = "The API is throttled to 10 requests a second with bursts of 20 unless told otherwise."
  }
  assert {
    condition     = aws_cloudwatch_log_group.api.retention_in_days == 14
    error_message = "API logs are kept for 14 days unless told otherwise."
  }
}

run "outputs" {
  command = apply

  assert {
    condition     = output.api_url == aws_apigatewayv2_api.http.api_endpoint && output.api_function_name == "froop-dev-api"
    error_message = "The API's URL and the function's name must be outputs."
  }
}
