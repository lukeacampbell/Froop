# WEB-T03: the public API. An HTTP API in front of the API Lambda (services/api),
# with a JWT authorizer on every route except GET /health (WEB-001, WEB-005).

locals {
  api_name = "${var.name_prefix}-api"

  # The item families the API may read and write (the Requirements Intake row):
  # everything under a student, and nothing else.
  api_student_keys = ["USER#*"]
  # Read only: the one catalog source and the catalog listing (WEB-015).
  api_catalog_keys = ["SOURCE#jobicy.engineering", "CATALOG"]

  api_policy_statements = concat(
    [
      {
        Sid      = "WriteItsOwnLogs"
        Effect   = "Allow"
        Action   = ["logs:CreateLogStream", "logs:PutLogEvents"]
        Resource = "${aws_cloudwatch_log_group.api.arn}:*"
      },
      {
        Sid    = "StudentItems"
        Effect = "Allow"
        Action = [
          "dynamodb:GetItem", "dynamodb:BatchGetItem", "dynamodb:Query",
          "dynamodb:PutItem", "dynamodb:UpdateItem", "dynamodb:DeleteItem",
          "dynamodb:BatchWriteItem", "dynamodb:ConditionCheckItem",
        ]
        Resource  = [var.table_arn, "${var.table_arn}/index/GSI3"]
        Condition = { "ForAllValues:StringLike" = { "dynamodb:LeadingKeys" = local.api_student_keys } }
      },
      {
        Sid       = "ReadTheCatalogSource"
        Effect    = "Allow"
        Action    = ["dynamodb:GetItem", "dynamodb:Query"]
        Resource  = [var.table_arn, "${var.table_arn}/index/GSI1"]
        Condition = { "ForAllValues:StringLike" = { "dynamodb:LeadingKeys" = local.api_catalog_keys } }
      },
      {
        # The presigned POST is signed with this role, and delete_bank removes the files (EB-I03).
        Sid      = "UploadedResumes"
        Effect   = "Allow"
        Action   = ["s3:PutObject", "s3:DeleteObject"]
        Resource = "${var.uploads_bucket_arn}/uploads/*"
      },
      {
        Sid       = "ListUploadedResumes"
        Effect    = "Allow"
        Action    = "s3:ListBucket"
        Resource  = var.uploads_bucket_arn
        Condition = { StringLike = { "s3:prefix" = "uploads/*" } }
      },
      {
        # A match's earlier resumes are the other files in its folder (WEB-007, DEL-009).
        Sid       = "ListResumes"
        Effect    = "Allow"
        Action    = "s3:ListBucket"
        Resource  = var.resumes_bucket_arn
        Condition = { StringLike = { "s3:prefix" = "resume/*" } }
      },
      {
        # WEB-003: the verified email address for a new student's Profile.
        Sid      = "ReadAStudentsEmail"
        Effect   = "Allow"
        Action   = "cognito-idp:AdminGetUser"
        Resource = aws_cognito_user_pool.students.arn
      },
      {
        Sid      = "ReadTheSigningKey"
        Effect   = "Allow"
        Action   = "secretsmanager:GetSecretValue"
        Resource = var.signing_key_secret_arn
      },
    ],
    var.match_queue_arn == null ? [] : [
      {
        Sid      = "SendRegenerationWork"
        Effect   = "Allow"
        Action   = "sqs:SendMessage"
        Resource = var.match_queue_arn
      },
    ],
  )
}

# --- The API Lambda --------------------------------------------------------------

resource "aws_cloudwatch_log_group" "api" {
  name              = "/aws/lambda/${local.api_name}"
  retention_in_days = var.log_retention_days
}

resource "aws_iam_role" "api" {
  name                 = local.api_name
  permissions_boundary = var.permissions_boundary_arn
  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect    = "Allow"
      Principal = { Service = "lambda.amazonaws.com" }
      Action    = "sts:AssumeRole"
    }]
  })
}

resource "aws_iam_role_policy" "api" {
  name   = "api"
  role   = aws_iam_role.api.id
  policy = jsonencode({ Version = "2012-10-17", Statement = local.api_policy_statements })
}

# No aws_lambda_function_url: the API is reachable only through API Gateway (WEB-005).
resource "aws_lambda_function" "api" {
  function_name = local.api_name
  role          = aws_iam_role.api.arn
  package_type  = "Image"
  image_uri     = var.api_image_uri
  architectures = ["x86_64"]
  timeout       = var.api_timeout_seconds
  memory_size   = var.api_memory_mb

  environment {
    variables = merge(
      {
        TABLE_NAME             = var.table_name
        USER_POOL_ID           = aws_cognito_user_pool.students.id
        UPLOADS_BUCKET         = var.uploads_bucket_name
        RESUMES_BUCKET         = var.resumes_bucket_name
        SIGNING_KEY_SECRET_ARN = var.signing_key_secret_arn
        # WEB-T04, OPS-014: what the API needs to sign a resume link.
        CLOUDFRONT_KEY_PAIR_ID = aws_cloudfront_public_key.signing.id
        RESUME_BASE_URL        = local.dashboard_url
      },
      var.match_queue_url == null ? {} : { MATCH_QUEUE_URL = var.match_queue_url },
    )
  }

  depends_on = [aws_iam_role_policy.api, aws_cloudwatch_log_group.api]
}

# --- API Gateway -----------------------------------------------------------------

resource "aws_apigatewayv2_api" "http" {
  name          = local.api_name
  protocol_type = "HTTP"

  # WEB-010. The preflight route below lets the browser's OPTIONS requests in without a token.
  cors_configuration {
    # The distribution's own address is always allowed (WEB-T04), plus the variable's origins.
    allow_origins = concat([local.dashboard_url], var.cors_allowed_origins)
    allow_methods = ["GET", "PUT", "POST", "DELETE"]
    allow_headers = ["authorization", "content-type", "idempotency-key"]
    max_age       = 600
  }
}

resource "aws_apigatewayv2_authorizer" "jwt" {
  api_id           = aws_apigatewayv2_api.http.id
  name             = "cognito"
  authorizer_type  = "JWT"
  identity_sources = ["$request.header.Authorization"]

  jwt_configuration {
    issuer   = "https://cognito-idp.${data.aws_region.current.region}.amazonaws.com/${aws_cognito_user_pool.students.id}"
    audience = [aws_cognito_user_pool_client.dashboard.id]
  }
}

resource "aws_apigatewayv2_integration" "api" {
  api_id                 = aws_apigatewayv2_api.http.id
  integration_type       = "AWS_PROXY"
  integration_uri        = aws_lambda_function.api.invoke_arn
  payload_format_version = "2.0"
}

# The one route without sign-in.
resource "aws_apigatewayv2_route" "health" {
  api_id             = aws_apigatewayv2_api.http.id
  route_key          = "GET /health"
  target             = "integrations/${aws_apigatewayv2_integration.api.id}"
  authorization_type = "NONE"
}

# A browser's CORS preflight carries no token, and `$default` would catch it and
# refuse it. AWS's guidance for a `$default` route with an authorizer is an
# `OPTIONS /{proxy+}` route without one, which takes priority over `$default`.
resource "aws_apigatewayv2_route" "preflight" {
  api_id             = aws_apigatewayv2_api.http.id
  route_key          = "OPTIONS /{proxy+}"
  target             = "integrations/${aws_apigatewayv2_integration.api.id}"
  authorization_type = "NONE"
}

# Everything else. An ID token has the right audience but no scope, so requiring the
# `openid` scope means only an access token is accepted (WEB-002).
resource "aws_apigatewayv2_route" "signed_in" {
  api_id               = aws_apigatewayv2_api.http.id
  route_key            = "$default"
  target               = "integrations/${aws_apigatewayv2_integration.api.id}"
  authorization_type   = "JWT"
  authorizer_id        = aws_apigatewayv2_authorizer.jwt.id
  authorization_scopes = ["openid"]
}

resource "aws_apigatewayv2_stage" "default" {
  api_id      = aws_apigatewayv2_api.http.id
  name        = "$default"
  auto_deploy = true

  default_route_settings {
    throttling_rate_limit  = var.api_throttle_rate
    throttling_burst_limit = var.api_throttle_burst
  }
}

resource "aws_lambda_permission" "api_gateway" {
  statement_id  = "AllowApiGateway"
  action        = "lambda:InvokeFunction"
  function_name = aws_lambda_function.api.function_name
  principal     = "apigateway.amazonaws.com"
  source_arn    = "${aws_apigatewayv2_api.http.execution_arn}/*/*"
}

# --- Alarms (OPS-I04) ------------------------------------------------------------

resource "aws_cloudwatch_metric_alarm" "api_5xx" {
  alarm_name          = "${local.api_name}-5xx"
  alarm_description   = "The API answered a request with a 5xx status."
  namespace           = "AWS/ApiGateway"
  metric_name         = "5xx"
  dimensions          = { ApiId = aws_apigatewayv2_api.http.id }
  statistic           = "Sum"
  period              = 300
  evaluation_periods  = 1
  threshold           = 0
  comparison_operator = "GreaterThanThreshold"
  treat_missing_data  = "notBreaching"
  alarm_actions       = [var.alarm_topic_arn]
}

resource "aws_cloudwatch_metric_alarm" "api_lambda_errors" {
  alarm_name          = "${local.api_name}-lambda-errors"
  alarm_description   = "The API Lambda failed or timed out."
  namespace           = "AWS/Lambda"
  metric_name         = "Errors"
  dimensions          = { FunctionName = aws_lambda_function.api.function_name }
  statistic           = "Sum"
  period              = 300
  evaluation_periods  = 1
  threshold           = 0
  comparison_operator = "GreaterThanThreshold"
  treat_missing_data  = "notBreaching"
  alarm_actions       = [var.alarm_topic_arn]
}

resource "aws_cloudwatch_metric_alarm" "api_latency" {
  alarm_name          = "${local.api_name}-latency"
  alarm_description   = "The API's p95 latency stayed above its limit for 15 minutes."
  namespace           = "AWS/ApiGateway"
  metric_name         = "Latency"
  dimensions          = { ApiId = aws_apigatewayv2_api.http.id }
  extended_statistic  = "p95"
  period              = 300
  evaluation_periods  = 3
  threshold           = var.api_latency_alarm_ms
  comparison_operator = "GreaterThanThreshold"
  treat_missing_data  = "notBreaching"
  alarm_actions       = [var.alarm_topic_arn]
}
