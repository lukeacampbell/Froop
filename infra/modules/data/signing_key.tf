# OPS-T07 criterion 2: the CloudFront signing key's secret (OPS-I03, OPS-014).
# Terraform creates it empty: the private key is put in by hand after the first
# deploy (OPS-T10), so no key ever appears in the repository, CI, or Terraform state.

variable "signing_key_reader_role_names" {
  description = "The only roles that may read the key: the API and the Notifier (OPS-I03)."
  type        = list(string)
  default     = null
}

variable "secret_recovery_window_days" {
  description = "How long a deleted secret can be restored (7 to 30)."
  type        = number
  default     = 7
}

locals {
  signing_key_readers = [for name in coalesce(var.signing_key_reader_role_names, ["${var.name_prefix}-api", "${var.name_prefix}-notifier"]) :
  "arn:aws:iam::${data.aws_caller_identity.current.account_id}:role/${name}"]
}

resource "aws_secretsmanager_secret" "signing_key" {
  name                    = "${var.name_prefix}-cloudfront-signing-key"
  description             = "The CloudFront signing key's private half, PEM. Set by hand (OPS-014); read only by the API and the Notifier."
  recovery_window_in_days = var.secret_recovery_window_days
}

# Only the two reader roles can read the value, whatever their IAM policies or anyone else's say.
resource "aws_secretsmanager_secret_policy" "signing_key" {
  secret_arn = aws_secretsmanager_secret.signing_key.arn
  policy = jsonencode({ Version = "2012-10-17", Statement = [{
    Sid       = "OnlyTheApiAndNotifierReadTheKey", Effect = "Deny", Principal = "*",
    Action    = "secretsmanager:GetSecretValue", Resource = "*",
    Condition = { StringNotEquals = { "aws:PrincipalArn" = local.signing_key_readers } }
  }] })
}

output "signing_key_secret_arn" { value = aws_secretsmanager_secret.signing_key.arn }
