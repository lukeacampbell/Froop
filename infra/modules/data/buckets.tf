# Criteria 2 to 5: three private buckets. Names carry the account ID, since bucket
# names are global. Bucket policies for static-site and resumes are WEB-T04's
# (infra/modules/app/cloudfront.tf): a bucket has one policy, so none is set here.
# The uploads bucket's event notification is EB-T07's (infra/modules/resumes/parser.tf).

data "aws_caller_identity" "current" {}

locals {
  buckets = {
    uploads     = "${var.name_prefix}-${data.aws_caller_identity.current.account_id}-uploads"
    resumes     = "${var.name_prefix}-${data.aws_caller_identity.current.account_id}-resumes"
    static_site = "${var.name_prefix}-${data.aws_caller_identity.current.account_id}-static-site"
  }
}

resource "aws_s3_bucket" "this" {
  for_each = local.buckets
  bucket   = each.value
}

resource "aws_s3_bucket_public_access_block" "this" {
  for_each                = aws_s3_bucket.this
  bucket                  = each.value.id
  block_public_acls       = true
  block_public_policy     = true
  ignore_public_acls      = true
  restrict_public_buckets = true
}

resource "aws_s3_bucket_ownership_controls" "this" {
  for_each = aws_s3_bucket.this
  bucket   = each.value.id
  rule { object_ownership = "BucketOwnerEnforced" }
}

resource "aws_s3_bucket_server_side_encryption_configuration" "this" {
  for_each = aws_s3_bucket.this
  bucket   = each.value.id
  rule {
    apply_server_side_encryption_by_default { sse_algorithm = "AES256" }
  }
}

# Criterion 2: the dashboard POSTs uploads straight to S3 with a presigned form (EB-018).
resource "aws_s3_bucket_cors_configuration" "uploads" {
  count  = length(var.upload_cors_origins) > 0 ? 1 : 0
  bucket = aws_s3_bucket.this["uploads"].id
  cors_rule {
    allowed_methods = ["POST"]
    allowed_origins = var.upload_cors_origins
    allowed_headers = ["*"]
    max_age_seconds = 3000
  }
}

# Only the uploads bucket's policy is set here: deny anything not over TLS.
resource "aws_s3_bucket_policy" "uploads" {
  bucket = aws_s3_bucket.this["uploads"].id
  policy = jsonencode({ Version = "2012-10-17", Statement = [{
    Sid       = "DenyInsecureTransport", Effect = "Deny", Principal = "*", Action = "s3:*",
    Resource  = [aws_s3_bucket.this["uploads"].arn, "${aws_s3_bucket.this["uploads"].arn}/*"],
    Condition = { Bool = { "aws:SecureTransport" = "false" } }
  }] })
  depends_on = [aws_s3_bucket_public_access_block.this]
}

# Criterion 3: resumes never expire (DEL-007); an optional move to Standard-IA is allowed.
resource "aws_s3_bucket_lifecycle_configuration" "resumes" {
  count  = var.resumes_infrequent_access_after_days == null ? 0 : 1
  bucket = aws_s3_bucket.this["resumes"].id
  rule {
    id     = "resumes-to-standard-ia"
    status = "Enabled"
    filter { prefix = "resume/" }
    transition {
      days          = var.resumes_infrequent_access_after_days
      storage_class = "STANDARD_IA"
    }
  }
}
