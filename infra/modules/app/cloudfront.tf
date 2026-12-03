# WEB-T04: one CloudFront distribution for the dashboard's static files and for
# resume PDFs behind signed URLs (WEB-007, WEB-010, DEL-I01).

locals {
  dashboard_origin_id = "static-site"
  resumes_origin_id   = "resumes"
  dashboard_url       = "https://${aws_cloudfront_distribution.dashboard.domain_name}"
}

# AWS's managed cache policies, looked up by name so no ID is hard-coded.
data "aws_cloudfront_cache_policy" "optimized" {
  name = "Managed-CachingOptimized"
}

data "aws_cloudfront_cache_policy" "disabled" {
  name = "Managed-CachingDisabled"
}

# CloudFront signs its requests to both buckets, so neither needs to be public.
resource "aws_cloudfront_origin_access_control" "s3" {
  name                              = "${var.name_prefix}-s3"
  description                       = "CloudFront's access to the static-site and resumes buckets"
  origin_access_control_origin_type = "s3"
  signing_behavior                  = "always"
  signing_protocol                  = "sigv4"
}

# OPS-014: Terraform holds only the public half of the signing key.
resource "aws_cloudfront_public_key" "signing" {
  name        = "${var.name_prefix}-resume-links"
  comment     = "Verifies signed links to resume PDFs"
  encoded_key = var.signing_public_key_pem
}

resource "aws_cloudfront_key_group" "signing" {
  name  = "${var.name_prefix}-resume-links"
  items = [aws_cloudfront_public_key.signing.id]
}

resource "aws_cloudfront_distribution" "dashboard" {
  enabled             = true
  comment             = "${var.name_prefix} dashboard and resume links"
  default_root_object = "index.html"
  price_class         = var.cloudfront_price_class
  http_version        = "http2"

  origin {
    origin_id                = local.dashboard_origin_id
    domain_name              = var.static_site_bucket_regional_domain_name
    origin_access_control_id = aws_cloudfront_origin_access_control.s3.id
  }

  origin {
    origin_id                = local.resumes_origin_id
    domain_name              = var.resumes_bucket_regional_domain_name
    origin_access_control_id = aws_cloudfront_origin_access_control.s3.id
  }

  # The dashboard. It uses hash routes, so only real files are ever requested (WEB-010).
  default_cache_behavior {
    target_origin_id       = local.dashboard_origin_id
    viewer_protocol_policy = "redirect-to-https"
    allowed_methods        = ["GET", "HEAD"]
    cached_methods         = ["GET", "HEAD"]
    cache_policy_id        = data.aws_cloudfront_cache_policy.optimized.id
    compress               = true
  }

  # Resume PDFs. A request needs a URL signed with the key in the key group (WEB-007).
  ordered_cache_behavior {
    path_pattern           = "resume/*"
    target_origin_id       = local.resumes_origin_id
    viewer_protocol_policy = "https-only"
    allowed_methods        = ["GET", "HEAD"]
    cached_methods         = ["GET", "HEAD"]
    cache_policy_id        = data.aws_cloudfront_cache_policy.disabled.id
    trusted_key_groups     = [aws_cloudfront_key_group.signing.id]
  }

  # No custom_error_response: a missing or refused file is an error, never index.html.
  # Otherwise an expired resume link would show the dashboard (WEB-010).

  restrictions {
    geo_restriction {
      restriction_type = "none"
    }
  }

  viewer_certificate {
    cloudfront_default_certificate = true
  }
}

# Only this distribution may read the two buckets (OPS-I02).
resource "aws_s3_bucket_policy" "static_site" {
  bucket = var.static_site_bucket_name
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Sid       = "CloudFrontReadsTheDashboard"
      Effect    = "Allow"
      Principal = { Service = "cloudfront.amazonaws.com" }
      Action    = "s3:GetObject"
      Resource  = "${var.static_site_bucket_arn}/*"
      Condition = { StringEquals = { "AWS:SourceArn" = aws_cloudfront_distribution.dashboard.arn } }
    }]
  })
}

resource "aws_s3_bucket_policy" "resumes" {
  bucket = var.resumes_bucket_name
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Sid       = "CloudFrontReadsResumes"
      Effect    = "Allow"
      Principal = { Service = "cloudfront.amazonaws.com" }
      Action    = "s3:GetObject"
      Resource  = "${var.resumes_bucket_arn}/resume/*"
      Condition = { StringEquals = { "AWS:SourceArn" = aws_cloudfront_distribution.dashboard.arn } }
    }]
  })
}
