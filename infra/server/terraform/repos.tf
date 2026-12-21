# Central repository service (intentd-repos) storage, encryption, network
# path and per-tenant IAM boundary (A3d design §7).
#
# - Bucket intent-<env>-repos: private, BucketOwnerEnforced, versioned,
#   SSE-KMS with S3 Bucket Keys, 7-day noncurrent-version retention, and a
#   policy denying non-TLS requests and requests outside the S3 gateway VPC
#   endpoint (except the cluster admin roles that run Terraform).
# - S3 gateway VPC endpoint on the private route tables (free; keeps pack
#   bytes off the NAT gateway).
# - Two-role IRSA boundary: the intentd-repos ServiceAccount assumes a base
#   role whose only permission is sts:AssumeRole + sts:TagSession on
#   repos-tenant with a required tenant session tag. repos-tenant scopes S3
#   object access and ListBucket to tenants/${aws:PrincipalTag/tenant}/* and
#   grants kms:GenerateDataKey + kms:Decrypt on the bucket KMS key.

resource "aws_kms_key" "repos" {
  description             = "${local.name} repository pack objects"
  enable_key_rotation     = true
  deletion_window_in_days = 30
}

resource "aws_kms_alias" "repos" {
  name          = "alias/${local.name}-repos"
  target_key_id = aws_kms_key.repos.key_id
}

resource "aws_vpc_endpoint" "s3" {
  vpc_id            = module.vpc.vpc_id
  service_name      = "com.amazonaws.${var.region}.s3"
  vpc_endpoint_type = "Gateway"
  route_table_ids   = module.vpc.private_route_table_ids

  tags = { Name = "${local.name}-s3" }
}

resource "aws_s3_bucket" "repos" {
  bucket = "${local.name}-repos"
}

resource "aws_s3_bucket_public_access_block" "repos" {
  bucket = aws_s3_bucket.repos.id

  block_public_acls       = true
  block_public_policy     = true
  ignore_public_acls      = true
  restrict_public_buckets = true
}

resource "aws_s3_bucket_ownership_controls" "repos" {
  bucket = aws_s3_bucket.repos.id

  rule {
    object_ownership = "BucketOwnerEnforced"
  }
}

resource "aws_s3_bucket_versioning" "repos" {
  bucket = aws_s3_bucket.repos.id

  versioning_configuration {
    status = "Enabled"
  }
}

resource "aws_s3_bucket_server_side_encryption_configuration" "repos" {
  bucket = aws_s3_bucket.repos.id

  rule {
    apply_server_side_encryption_by_default {
      sse_algorithm     = "aws:kms"
      kms_master_key_id = aws_kms_key.repos.arn
    }
    bucket_key_enabled = true
  }
}

resource "aws_s3_bucket_lifecycle_configuration" "repos" {
  bucket = aws_s3_bucket.repos.id

  depends_on = [aws_s3_bucket_versioning.repos]

  rule {
    id     = "noncurrent-and-incomplete-uploads"
    status = "Enabled"

    filter {}

    noncurrent_version_expiration {
      noncurrent_days = 7
    }

    abort_incomplete_multipart_upload {
      days_after_initiation = 7
    }
  }
}

resource "aws_s3_bucket_policy" "repos" {
  bucket = aws_s3_bucket.repos.id

  depends_on = [aws_s3_bucket_public_access_block.repos]

  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Sid       = "DenyInsecureTransport"
        Effect    = "Deny"
        Principal = "*"
        Action    = "s3:*"
        Resource = [
          aws_s3_bucket.repos.arn,
          "${aws_s3_bucket.repos.arn}/*",
        ]
        Condition = {
          Bool = {
            "aws:SecureTransport" = "false"
          }
        }
      },
      {
        Sid       = "DenyOutsideVpcEndpoint"
        Effect    = "Deny"
        Principal = "*"
        Action    = "s3:*"
        Resource = [
          aws_s3_bucket.repos.arn,
          "${aws_s3_bucket.repos.arn}/*",
        ]
        Condition = {
          StringNotEquals = {
            "aws:SourceVpce" = aws_vpc_endpoint.s3.id
          }
          ArnNotEquals = {
            "aws:PrincipalArn" = var.cluster_admin_principal_arns
          }
        }
      },
      {
        Sid       = "DenyNonKmsEncryption"
        Effect    = "Deny"
        Principal = "*"
        Action    = "s3:PutObject"
        Resource  = "${aws_s3_bucket.repos.arn}/*"
        Condition = {
          # Allow omitted headers (bucket default SSE-KMS applies), but deny
          # explicit overrides such as AES256. Note: StringNotEqualsIfExists in
          # a Deny evaluates to true when the key is absent, which would block
          # bucket-default uploads.
          Null = {
            "s3:x-amz-server-side-encryption" = "false"
          }
          StringNotEquals = {
            "s3:x-amz-server-side-encryption" = "aws:kms"
          }
        }
      },
    ]
  })
}

# --- IRSA base role and per-tenant STS role ----------------------------------
# Split into module.repos_irsa (create_policy = false) -> repos_tenant ->
# aws_iam_role_policy.repos_assume_tenant so Terraform has no cycle between
# the base role's AssumeRole policy and repos_tenant's trust policy.

module "repos_irsa" {
  source  = "terraform-aws-modules/iam/aws//modules/iam-role-for-service-accounts"
  version = "6.12.0"

  name = "${local.name}-repos"

  oidc_providers = {
    this = merge(local.oidc_provider, {
      namespace_service_accounts = ["${var.repos_namespace}:${var.repos_service_account}"]
    })
  }

  create_policy = false
}

resource "aws_iam_role" "repos_tenant" {
  name                 = "${local.name}-repos-tenant"
  max_session_duration = 3600

  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Sid    = "AllowReposBaseRoleWithTenantTag"
        Effect = "Allow"
        Principal = {
          AWS = module.repos_irsa.arn
        }
        Action = [
          "sts:AssumeRole",
          "sts:TagSession",
        ]
        Condition = {
          StringLike = {
            "aws:RequestTag/tenant" = "?*"
          }
          StringNotLike = {
            "aws:RequestTag/tenant" = ["*/*", "*..*"]
          }
          "ForAllValues:StringEquals" = {
            "aws:TagKeys" = ["tenant"]
          }
        }
      },
    ]
  })
}

resource "aws_iam_role_policy" "repos_assume_tenant" {
  name = "${local.name}-repos-assume-tenant"
  role = module.repos_irsa.name

  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Sid      = "AssumeReposTenantRole"
        Effect   = "Allow"
        Action   = ["sts:AssumeRole", "sts:TagSession"]
        Resource = aws_iam_role.repos_tenant.arn
        Condition = {
          StringLike = {
            "aws:RequestTag/tenant" = "?*"
          }
          StringNotLike = {
            "aws:RequestTag/tenant" = ["*/*", "*..*"]
          }
          "ForAllValues:StringEquals" = {
            "aws:TagKeys" = ["tenant"]
          }
        }
      },
    ]
  })
}

resource "aws_iam_role_policy" "repos_tenant" {
  name = "${local.name}-repos-tenant-s3-kms"
  role = aws_iam_role.repos_tenant.name

  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Sid    = "TenantObjects"
        Effect = "Allow"
        Action = [
          "s3:GetObject",
          "s3:PutObject",
          "s3:DeleteObject",
          "s3:AbortMultipartUpload",
        ]
        Resource = [
          "${aws_s3_bucket.repos.arn}/tenants/$${aws:PrincipalTag/tenant}/*",
        ]
      },
      {
        Sid      = "TenantListBucket"
        Effect   = "Allow"
        Action   = ["s3:ListBucket"]
        Resource = [aws_s3_bucket.repos.arn]
        Condition = {
          StringLike = {
            "s3:prefix" = "tenants/$${aws:PrincipalTag/tenant}/*"
          }
        }
      },
      {
        Sid    = "BucketKey"
        Effect = "Allow"
        Action = [
          "kms:GenerateDataKey",
          "kms:Decrypt",
        ]
        Resource = [aws_kms_key.repos.arn]
        Condition = {
          StringEquals = {
            "kms:ViaService" = "s3.${var.region}.amazonaws.com"
          }
        }
      },
    ]
  })
}
