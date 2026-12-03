# Step 2 of the first run (README.md): copy to backend.tf, then
#   terraform init -migrate-state -backend-config="bucket=froop-tfstate-<account ID>"
# so bootstrap's own state moves into the bucket it created, with native locking (OPS-001).
terraform {
  backend "s3" {
    key          = "froop/bootstrap/terraform.tfstate"
    region       = "us-east-1"
    encrypt      = true
    use_lockfile = true
  }
}
