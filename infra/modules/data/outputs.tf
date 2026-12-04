# OPS-I02: the names and ARNs each area's module takes as inputs (OPS-I01).
output "table_name" { value = aws_dynamodb_table.main.name }
output "table_arn" { value = aws_dynamodb_table.main.arn }

output "uploads_bucket_name" { value = aws_s3_bucket.this["uploads"].bucket }
output "uploads_bucket_arn" { value = aws_s3_bucket.this["uploads"].arn }
output "upload_cors_origins" { value = var.upload_cors_origins }

output "resumes_bucket_name" { value = aws_s3_bucket.this["resumes"].bucket }
output "resumes_bucket_arn" { value = aws_s3_bucket.this["resumes"].arn }
output "resumes_bucket_regional_domain_name" { value = aws_s3_bucket.this["resumes"].bucket_regional_domain_name }

output "static_site_bucket_name" { value = aws_s3_bucket.this["static_site"].bucket }
output "static_site_bucket_arn" { value = aws_s3_bucket.this["static_site"].arn }
output "static_site_bucket_regional_domain_name" { value = aws_s3_bucket.this["static_site"].bucket_regional_domain_name }
