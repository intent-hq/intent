# Secret containers only. Terraform never sees a secret value: an operator
# puts each one with the AWS CLI (README.md, step 4) and External Secrets
# copies it into the cluster.

resource "aws_kms_key" "secrets" {
  description             = "${local.name} Secrets Manager secrets"
  enable_key_rotation     = true
  deletion_window_in_days = 30
}

resource "aws_kms_alias" "secrets" {
  name          = "alias/${local.name}-secrets"
  target_key_id = aws_kms_key.secrets.key_id
}

resource "aws_secretsmanager_secret" "this" {
  for_each = toset(var.secret_names)

  name                    = "${local.secret_prefix}/${each.value}"
  kms_key_id              = aws_kms_key.secrets.arn
  recovery_window_in_days = var.secret_recovery_window_days
}
