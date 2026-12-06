# OPS-T04: plan and mock-apply checks with a mocked AWS provider (no account, no credentials).
mock_provider "aws" {
  mock_data "aws_caller_identity" {
    defaults = { account_id = "123456789012" }
  }
  mock_resource "aws_secretsmanager_secret" {
    defaults = { arn = "arn:aws:secretsmanager:us-east-1:123456789012:secret:froop-dev-cloudfront-signing-key-AbCdEf" }
  }
  mock_resource "aws_s3_bucket" {
    defaults = { arn = "arn:aws:s3:::froop-dev-123456789012-mock" }
  }
}

variables {
  upload_cors_origins = ["https://d111111abcdef8.cloudfront.net", "http://localhost:5173"]
}

run "table_matches_table_json" {
  command = plan
  assert {
    condition     = aws_dynamodb_table.main.name == "froop-dev" && aws_dynamodb_table.main.billing_mode == "PAY_PER_REQUEST"
    error_message = "Criterion 1: one on-demand table, named for the environment."
  }
  assert {
    condition     = aws_dynamodb_table.main.hash_key == "PK" && aws_dynamodb_table.main.range_key == "SK"
    error_message = "Criterion 1: PK and SK, as DB-T01 defines."
  }
  assert {
    condition     = toset([for g in aws_dynamodb_table.main.global_secondary_index : g.name]) == toset(["GSI1", "GSI2", "GSI3"])
    error_message = "Criterion 1: GSI1 to GSI3, and no other index."
  }
  assert {
    condition     = one([for g in aws_dynamodb_table.main.global_secondary_index : g.projection_type if g.name == "GSI2"]) == "KEYS_ONLY" && toset(one([for g in aws_dynamodb_table.main.global_secondary_index : g.non_key_attributes if g.name == "GSI3"])) == toset(["createdAt", "renderStatus", "notifyStatus", "appliedAt", "generation", "pdfKey", "title", "company", "location"])
    error_message = "Criterion 1: each index has the projection table.json gives it."
  }
  assert {
    condition     = length(aws_dynamodb_table.main.attribute) == 8
    error_message = "Criterion 1: exactly the eight key attributes."
  }
  assert {
    condition     = aws_dynamodb_table.main.ttl[0].attribute_name == "expiresAt" && aws_dynamodb_table.main.ttl[0].enabled
    error_message = "Criterion 1: TTL on expiresAt."
  }
  assert {
    condition     = aws_dynamodb_table.main.deletion_protection_enabled
    error_message = "Criterion 6: deletion protection is on by default (OPS-015)."
  }
}

run "buckets" {
  command = plan
  assert {
    condition     = length(aws_s3_bucket.this) == 3 && aws_s3_bucket.this["uploads"].bucket == "froop-dev-123456789012-uploads"
    error_message = "Criteria 2 to 4: uploads, resumes, and static-site, named with the account ID."
  }
  assert {
    condition     = alltrue([for b in aws_s3_bucket_public_access_block.this : b.block_public_acls && b.block_public_policy && b.ignore_public_acls && b.restrict_public_buckets])
    error_message = "Criterion 5: public access is blocked on all three buckets."
  }
  assert {
    condition     = one(aws_s3_bucket_cors_configuration.uploads[0].cors_rule).allowed_methods == toset(["POST"])
    error_message = "Criterion 2: the dashboard can only POST uploads."
  }
  assert {
    condition     = length(aws_s3_bucket_lifecycle_configuration.resumes) == 0
    error_message = "Criterion 3: no rule ever expires a resume (DEL-007)."
  }
}

run "only_the_uploads_bucket_gets_a_policy_here" {
  command = apply
  assert {
    condition     = strcontains(aws_s3_bucket_policy.uploads.policy, "aws:SecureTransport")
    error_message = "Uploads must be reached over TLS only."
  }
}

run "resumes_may_move_to_infrequent_access" {
  command = plan
  variables { resumes_infrequent_access_after_days = 30 }
  assert {
    condition     = one(one(aws_s3_bucket_lifecycle_configuration.resumes[0].rule).transition).storage_class == "STANDARD_IA" && length(one(aws_s3_bucket_lifecycle_configuration.resumes[0].rule).expiration) == 0
    error_message = "Criterion 3: the optional move to Standard-IA, never an expiry."
  }
}

run "cors_origins_are_checked" {
  command = plan
  variables { upload_cors_origins = ["https://*.example.com"] }
  expect_failures = [var.upload_cors_origins]
}

run "signing_key_secret" {
  command = apply
  assert {
    condition     = aws_secretsmanager_secret.signing_key.name == "froop-dev-cloudfront-signing-key"
    error_message = "OPS-T07 criterion 2: the secret exists, created empty."
  }
  assert {
    condition     = strcontains(aws_secretsmanager_secret_policy.signing_key.policy, "role/froop-dev-api") && strcontains(aws_secretsmanager_secret_policy.signing_key.policy, "role/froop-dev-notifier") && strcontains(aws_secretsmanager_secret_policy.signing_key.policy, "StringNotEquals")
    error_message = "OPS-T07 criterion 2: everyone except the api and notifier roles is denied the value."
  }
}
