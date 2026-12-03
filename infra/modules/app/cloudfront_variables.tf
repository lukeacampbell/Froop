# WEB-T04: settings for the CloudFront distribution. The buckets come from the
# `data` module (OPS-T04, OPS-I02).

variable "static_site_bucket_name" {
  description = "The static-site bucket's name."
  type        = string
}

variable "static_site_bucket_arn" {
  description = "The static-site bucket's ARN."
  type        = string
}

variable "static_site_bucket_regional_domain_name" {
  description = "The static-site bucket's regional domain name, which CloudFront uses as its origin."
  type        = string
}

variable "resumes_bucket_regional_domain_name" {
  description = "The resumes bucket's regional domain name, which CloudFront uses as its origin."
  type        = string
}

variable "signing_public_key_pem" {
  description = "The public half of the CloudFront signing key, in PEM form, from the file committed under infra/ (OPS-014). The private half is only in Secrets Manager."
  type        = string
  validation {
    condition     = can(regex("^-----BEGIN PUBLIC KEY-----", trimspace(var.signing_public_key_pem))) && !strcontains(var.signing_public_key_pem, "PRIVATE KEY")
    error_message = "Supply the public key in PEM form. Never pass a private key to Terraform."
  }
}

variable "cloudfront_price_class" {
  description = "Which CloudFront edge locations serve the dashboard. PriceClass_100 is the cheapest."
  type        = string
  default     = "PriceClass_100"
}
