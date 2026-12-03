# WEB-T02: sign-in (WEB-002, WEB-004). A user pool, its hosted UI, and one public
# app client for the dashboard. The student's Cognito `sub` is their identity
# everywhere in Froop (WEB-I02).

data "aws_region" "current" {}

resource "aws_cognito_user_pool" "students" {
  name                = "${var.name_prefix}-students"
  deletion_protection = var.deletion_protection ? "ACTIVE" : "INACTIVE"

  # Students sign in with their email address, and it must be verified.
  username_attributes      = ["email"]
  auto_verified_attributes = ["email"]

  username_configuration {
    case_sensitive = false
  }

  # WEB-004: with self sign-up off, only an administrator can create accounts. The
  # hosted UI then shows no sign-up link, and Cognito refuses a sign-up request.
  admin_create_user_config {
    allow_admin_create_user_only = !var.self_sign_up_enabled
  }

  account_recovery_setting {
    recovery_mechanism {
      name     = "verified_email"
      priority = 1
    }
  }

  password_policy {
    minimum_length                   = 12
    require_lowercase                = true
    require_uppercase                = true
    require_numbers                  = true
    require_symbols                  = false
    temporary_password_validity_days = 7
  }

  # Cognito's own sender is enough for verification emails, so sign-up doesn't
  # depend on SES (OPS-008).
  email_configuration {
    email_sending_account = "COGNITO_DEFAULT"
  }

  verification_message_template {
    default_email_option = "CONFIRM_WITH_CODE"
  }
}

resource "aws_cognito_user_pool_domain" "hosted_ui" {
  domain       = var.hosted_ui_domain_prefix
  user_pool_id = aws_cognito_user_pool.students.id
}

resource "aws_cognito_user_pool_client" "dashboard" {
  name         = "${var.name_prefix}-dashboard"
  user_pool_id = aws_cognito_user_pool.students.id

  # WEB-002: a public client. A browser can't keep a secret, so PKCE protects the code.
  generate_secret = false

  allowed_oauth_flows_user_pool_client = true
  allowed_oauth_flows                  = ["code"]
  allowed_oauth_scopes                 = ["openid", "email"]
  supported_identity_providers         = ["COGNITO"]

  # The distribution's own address is always allowed (WEB-T04), plus the variables' URLs.
  callback_urls = concat(["${local.dashboard_url}/"], var.callback_urls)
  logout_urls   = concat(["${local.dashboard_url}/"], var.sign_out_urls)

  # Sign-in happens through the hosted UI. SRP is the flow it signs in with; the
  # plain-password and admin flows stay closed.
  explicit_auth_flows = ["ALLOW_REFRESH_TOKEN_AUTH", "ALLOW_USER_SRP_AUTH"]

  prevent_user_existence_errors = "ENABLED"
  enable_token_revocation       = true

  access_token_validity  = 60
  id_token_validity      = 60
  refresh_token_validity = 1
  token_validity_units {
    access_token  = "minutes"
    id_token      = "minutes"
    refresh_token = "days"
  }
}
