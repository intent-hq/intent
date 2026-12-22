# Shared per-tenant object storage (intent-<env>-objects), encryption, network
# path, and per-tenant IAM boundaries for intentd-repos (A3d design §7) and
# intentd-server (A7 design §5), sharing tenants/<tenant>/<kind>/... in one
# bucket with disjoint kind prefixes.
#
# - Bucket intent-<env>-objects: private, BucketOwnerEnforced, versioned,
#   SSE-KMS with S3 Bucket Keys, 7-day noncurrent-version retention, and a
#   policy denying non-TLS requests, explicit non-KMS overrides, and requests
#   outside the S3 gateway VPC endpoint (except the cluster admin roles that
#   run Terraform).
# - S3 gateway VPC endpoint on the private route tables (free; keeps object
#   bytes off the NAT gateway).
# - Two-role IRSA boundary for intentd-repos: the intentd-repos ServiceAccount
#   assumes a base role whose only permission is sts:AssumeRole + sts:TagSession
#   on repos-tenant with a required tenant session tag. repos-tenant scopes S3
#   object access and ListBucket strictly to
#   tenants/${aws:PrincipalTag/tenant}/repos/* (cannot reach other kinds in the
#   shared bucket) and grants kms:GenerateDataKey + kms:Decrypt on the bucket
#   KMS key via S3.
# - Two-role IRSA boundary for intentd-server: the intentd-server ServiceAccount
#   assumes a base role whose only permission is sts:AssumeRole + sts:TagSession
#   on server-tenant with the same tenant session tag conditions. server-tenant
#   scopes S3 object access and ListBucket strictly to
#   tenants/${aws:PrincipalTag/tenant}/{attachments,note-assets,apps,script-output}/*
#   (cannot reach repos/) and grants kms:GenerateDataKey + kms:Decrypt via S3.

moved {
  from = aws_kms_key.repos
  to   = aws_kms_key.objects
}

moved {
  from = aws_kms_alias.repos
  to   = aws_kms_alias.objects
}

moved {
  from = aws_s3_bucket.repos
  to   = aws_s3_bucket.objects
}

moved {
  from = aws_s3_bucket_public_access_block.repos
  to   = aws_s3_bucket_public_access_block.objects
}

moved {
  from = aws_s3_bucket_ownership_controls.repos
  to   = aws_s3_bucket_ownership_controls.objects
}

moved {
  from = aws_s3_bucket_versioning.repos
  to   = aws_s3_bucket_versioning.objects
}

moved {
  from = aws_s3_bucket_server_side_encryption_configuration.repos
  to   = aws_s3_bucket_server_side_encryption_configuration.objects
}

moved {
  from = aws_s3_bucket_lifecycle_configuration.repos
  to   = aws_s3_bucket_lifecycle_configuration.objects
}

moved {
  from = aws_s3_bucket_policy.repos
  to   = aws_s3_bucket_policy.objects
}

resource "aws_kms_key" "objects" {
  description             = "${local.name} tenant objects"
  enable_key_rotation     = true
  deletion_window_in_days = 30
}

resource "aws_kms_alias" "objects" {
  name          = "alias/${local.name}-objects"
  target_key_id = aws_kms_key.objects.key_id
}

resource "aws_vpc_endpoint" "s3" {
  vpc_id            = module.vpc.vpc_id
  service_name      = "com.amazonaws.${var.region}.s3"
  vpc_endpoint_type = "Gateway"
  route_table_ids   = module.vpc.private_route_table_ids

  tags = { Name = "${local.name}-s3" }
}

resource "aws_s3_bucket" "objects" {
  bucket = "${local.name}-objects"
}

resource "aws_s3_bucket_public_access_block" "objects" {
  bucket = aws_s3_bucket.objects.id

  block_public_acls       = true
  block_public_policy     = true
  ignore_public_acls      = true
  restrict_public_buckets = true
}

resource "aws_s3_bucket_ownership_controls" "objects" {
  bucket = aws_s3_bucket.objects.id

  rule {
    object_ownership = "BucketOwnerEnforced"
  }
}

resource "aws_s3_bucket_versioning" "objects" {
  bucket = aws_s3_bucket.objects.id

  versioning_configuration {
    status = "Enabled"
  }
}

resource "aws_s3_bucket_server_side_encryption_configuration" "objects" {
  bucket = aws_s3_bucket.objects.id

  rule {
    apply_server_side_encryption_by_default {
      sse_algorithm     = "aws:kms"
      kms_master_key_id = aws_kms_key.objects.arn
    }
    bucket_key_enabled = true
  }
}

resource "aws_s3_bucket_lifecycle_configuration" "objects" {
  bucket = aws_s3_bucket.objects.id

  depends_on = [aws_s3_bucket_versioning.objects]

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

resource "aws_s3_bucket_policy" "objects" {
  bucket = aws_s3_bucket.objects.id

  depends_on = [aws_s3_bucket_public_access_block.objects]

  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Sid       = "DenyInsecureTransport"
        Effect    = "Deny"
        Principal = "*"
        Action    = "s3:*"
        Resource = [
          aws_s3_bucket.objects.arn,
          "${aws_s3_bucket.objects.arn}/*",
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
          aws_s3_bucket.objects.arn,
          "${aws_s3_bucket.objects.arn}/*",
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
        Resource  = "${aws_s3_bucket.objects.arn}/*"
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
        Sid    = "TenantRepoObjects"
        Effect = "Allow"
        Action = [
          "s3:GetObject",
          "s3:PutObject",
          "s3:DeleteObject",
          "s3:AbortMultipartUpload",
        ]
        Resource = [
          "${aws_s3_bucket.objects.arn}/tenants/$${aws:PrincipalTag/tenant}/repos/*",
        ]
      },
      {
        Sid      = "TenantRepoListBucket"
        Effect   = "Allow"
        Action   = ["s3:ListBucket"]
        Resource = [aws_s3_bucket.objects.arn]
        Condition = {
          StringLike = {
            "s3:prefix" = "tenants/$${aws:PrincipalTag/tenant}/repos/*"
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
        Resource = [aws_kms_key.objects.arn]
        Condition = {
          StringEquals = {
            "kms:ViaService" = "s3.${var.region}.amazonaws.com"
          }
        }
      },
    ]
  })
}

# --- Server IRSA base role and per-tenant STS role (A7 §5) -------------------
# Same two-role pattern as repos above, scoped strictly to the four server
# object kinds (attachments, note-assets, apps, script-output) with no access
# to repos/.

module "server_irsa" {
  source  = "terraform-aws-modules/iam/aws//modules/iam-role-for-service-accounts"
  version = "6.12.0"

  name = "${local.name}-server"

  oidc_providers = {
    this = merge(local.oidc_provider, {
      namespace_service_accounts = ["${var.server_namespace}:${var.server_service_account}"]
    })
  }

  create_policy = false
}

resource "aws_iam_role" "server_tenant" {
  name                 = "${local.name}-server-tenant"
  max_session_duration = 3600

  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Sid    = "AllowServerBaseRoleWithTenantTag"
        Effect = "Allow"
        Principal = {
          AWS = module.server_irsa.arn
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

resource "aws_iam_role_policy" "server_assume_tenant" {
  name = "${local.name}-server-assume-tenant"
  role = module.server_irsa.name

  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Sid      = "AssumeServerTenantRole"
        Effect   = "Allow"
        Action   = ["sts:AssumeRole", "sts:TagSession"]
        Resource = aws_iam_role.server_tenant.arn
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

resource "aws_iam_role_policy" "server_tenant" {
  name = "${local.name}-server-tenant-s3-kms"
  role = aws_iam_role.server_tenant.name

  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Sid    = "TenantServerObjects"
        Effect = "Allow"
        Action = [
          "s3:GetObject",
          "s3:PutObject",
          "s3:DeleteObject",
          "s3:AbortMultipartUpload",
        ]
        Resource = [
          "${aws_s3_bucket.objects.arn}/tenants/$${aws:PrincipalTag/tenant}/attachments/*",
          "${aws_s3_bucket.objects.arn}/tenants/$${aws:PrincipalTag/tenant}/note-assets/*",
          "${aws_s3_bucket.objects.arn}/tenants/$${aws:PrincipalTag/tenant}/apps/*",
          "${aws_s3_bucket.objects.arn}/tenants/$${aws:PrincipalTag/tenant}/script-output/*",
        ]
      },
      {
        Sid      = "TenantServerListBucket"
        Effect   = "Allow"
        Action   = ["s3:ListBucket"]
        Resource = [aws_s3_bucket.objects.arn]
        Condition = {
          StringLike = {
            "s3:prefix" = [
              "tenants/$${aws:PrincipalTag/tenant}/attachments/*",
              "tenants/$${aws:PrincipalTag/tenant}/note-assets/*",
              "tenants/$${aws:PrincipalTag/tenant}/apps/*",
              "tenants/$${aws:PrincipalTag/tenant}/script-output/*",
            ]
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
        Resource = [aws_kms_key.objects.arn]
        Condition = {
          StringEquals = {
            "kms:ViaService" = "s3.${var.region}.amazonaws.com"
          }
        }
      },
    ]
  })
}
