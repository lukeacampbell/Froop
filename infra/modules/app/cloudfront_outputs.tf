# WEB-T04 criterion 5. None of these is a secret.

output "distribution_domain_name" {
  description = "The dashboard's domain, without a scheme."
  value       = aws_cloudfront_distribution.dashboard.domain_name
}

output "dashboard_url" {
  description = "The dashboard's address: a Cognito callback URL and a CORS origin."
  value       = local.dashboard_url
}

output "distribution_id" {
  description = "The distribution's ID, for the publish step's invalidation (OPS-012)."
  value       = aws_cloudfront_distribution.dashboard.id
}

output "cloudfront_key_pair_id" {
  description = "The ID of the signing key's public half. The Notifier signs digest links with it too (OPS-014)."
  value       = aws_cloudfront_public_key.signing.id
}
