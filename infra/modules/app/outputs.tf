# WEB-T02 criterion 5: what the API's authorizer (WEB-T03) and the dashboard's build
# (WEB-T16) need. None of these is a secret.

output "user_pool_id" {
  description = "The user pool's ID."
  value       = aws_cognito_user_pool.students.id
}

output "user_pool_client_id" {
  description = "The dashboard's app client ID. The JWT authorizer's audience, and VITE_COGNITO_CLIENT_ID."
  value       = aws_cognito_user_pool_client.dashboard.id
}

output "hosted_ui_domain" {
  description = "The hosted UI's domain, without a scheme. VITE_COGNITO_DOMAIN."
  value       = "${aws_cognito_user_pool_domain.hosted_ui.domain}.auth.${data.aws_region.current.region}.amazoncognito.com"
}

output "issuer_url" {
  description = "The user pool's token issuer. The JWT authorizer's issuer, and VITE_COGNITO_AUTHORITY."
  value       = "https://cognito-idp.${data.aws_region.current.region}.amazonaws.com/${aws_cognito_user_pool.students.id}"
}
