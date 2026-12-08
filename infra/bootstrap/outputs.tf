# The values the froop-dev GitHub environment's variables and envs/dev/backend.hcl need.
output "state_bucket" { value = aws_s3_bucket.state.bucket }
output "deploy_role_arn" { value = aws_iam_role.deploy.arn }
output "plan_role_arn" { value = aws_iam_role.plan.arn }
output "smoke_role_arn" { value = aws_iam_role.smoke.arn }
output "permissions_boundary_arn" { value = aws_iam_policy.boundary.arn }
output "ecr_repository_urls" { value = { for name, repo in aws_ecr_repository.this : name => repo.repository_url } }
