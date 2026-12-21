# Plan-time checks for the repository service infrastructure (repos.tf):
# S3 bucket hardening, TLS-only and VPC-endpoint-only bucket policy, KMS key
# with rotation and Bucket Keys, S3 gateway VPC endpoint, and the two-role
# IRSA -> repos-tenant STS session-tag IAM boundary.

mock_provider "aws" {
  mock_data "aws_availability_zones" {
    defaults = {
      names    = ["us-east-2a", "us-east-2b", "us-east-2c"]
      zone_ids = ["use2-az1", "use2-az2", "use2-az3"]
    }
  }

  mock_data "aws_partition" {
    defaults = {
      partition  = "aws"
      dns_suffix = "amazonaws.com"
    }
  }

  mock_data "aws_caller_identity" {
    defaults = {
      account_id = "111111111111"
      arn        = "arn:aws:iam::111111111111:role/plan"
    }
  }

  mock_data "aws_iam_session_context" {
    defaults = {
      issuer_arn = "arn:aws:iam::111111111111:role/plan"
    }
  }

  mock_data "aws_iam_policy_document" {
    defaults = {
      json = "{\"Version\":\"2012-10-17\",\"Statement\":[]}"
    }
  }

  mock_data "aws_region" {
    defaults = {
      name   = "us-east-2"
      region = "us-east-2"
    }
  }
}

mock_provider "helm" {}
mock_provider "tls" {}
mock_provider "time" {}
mock_provider "null" {}
mock_provider "cloudinit" {}

variables {
  environment                            = "staging"
  cloud_zone_name                        = "staging.intentapp.dev"
  accounts_zone_name                     = "staging.intentapp.dev"
  cloud_domain                           = "cloud.staging.intentapp.dev"
  accounts_domain                        = "accounts.staging.intentapp.dev"
  accounts_server_keepalive_idle_seconds = 75
  cluster_admin_principal_arns           = ["arn:aws:iam::111111111111:role/intent-admin"]
}

run "objects_bucket_kms_endpoint_and_repos_iam" {
  command = plan

  override_resource {
    target          = aws_s3_bucket.objects
    override_during = plan
    values = {
      id  = "intent-staging-objects"
      arn = "arn:aws:s3:::intent-staging-objects"
    }
  }

  override_resource {
    target          = aws_kms_key.objects
    override_during = plan
    values = {
      arn = "arn:aws:kms:us-east-2:111111111111:key/00000000-0000-0000-0000-000000000000"
    }
  }

  override_resource {
    target          = aws_vpc_endpoint.s3
    override_during = plan
    values = {
      id = "vpce-0123456789abcdef0"
    }
  }

  override_resource {
    target          = aws_iam_role.repos_tenant
    override_during = plan
    values = {
      arn = "arn:aws:iam::111111111111:role/intent-staging-repos-tenant"
    }
  }

  override_module {
    target          = module.repos_irsa
    override_during = plan
    outputs = {
      arn  = "arn:aws:iam::111111111111:role/intent-staging-repos"
      name = "intent-staging-repos"
    }
  }

  assert {
    condition     = aws_s3_bucket.objects.bucket == "intent-staging-objects"
    error_message = "Bucket name must be intent-<env>-objects."
  }

  assert {
    condition     = aws_kms_alias.objects.name == "alias/intent-staging-objects"
    error_message = "KMS alias must be alias/intent-<env>-objects."
  }

  assert {
    condition = (
      aws_s3_bucket_public_access_block.objects.block_public_acls &&
      aws_s3_bucket_public_access_block.objects.block_public_policy &&
      aws_s3_bucket_public_access_block.objects.ignore_public_acls &&
      aws_s3_bucket_public_access_block.objects.restrict_public_buckets
    )
    error_message = "All four S3 public access block settings must be enabled."
  }

  assert {
    condition     = one(aws_s3_bucket_ownership_controls.objects.rule).object_ownership == "BucketOwnerEnforced"
    error_message = "Bucket ownership must be BucketOwnerEnforced."
  }

  assert {
    condition     = one(aws_s3_bucket_versioning.objects.versioning_configuration).status == "Enabled"
    error_message = "Bucket versioning must be Enabled."
  }

  assert {
    condition     = aws_kms_key.objects.enable_key_rotation == true
    error_message = "KMS key rotation must be enabled."
  }

  assert {
    condition = (
      one(aws_s3_bucket_server_side_encryption_configuration.objects.rule).bucket_key_enabled == true &&
      one(one(aws_s3_bucket_server_side_encryption_configuration.objects.rule).apply_server_side_encryption_by_default).sse_algorithm == "aws:kms"
    )
    error_message = "Bucket must use SSE-KMS with S3 Bucket Keys enabled."
  }

  assert {
    condition = anytrue([
      for r in aws_s3_bucket_lifecycle_configuration.objects.rule :
      r.status == "Enabled" &&
      length(r.noncurrent_version_expiration) == 1 &&
      one(r.noncurrent_version_expiration).noncurrent_days == 7 &&
      length(r.abort_incomplete_multipart_upload) == 1 &&
      one(r.abort_incomplete_multipart_upload).days_after_initiation == 7
    ])
    error_message = "Lifecycle must expire noncurrent versions and abort incomplete multipart uploads after 7 days."
  }

  assert {
    condition = (
      aws_vpc_endpoint.s3.vpc_endpoint_type == "Gateway" &&
      aws_vpc_endpoint.s3.service_name == "com.amazonaws.us-east-2.s3"
    )
    error_message = "S3 VPC endpoint must be a Gateway endpoint in the stack region."
  }

  assert {
    condition = anytrue([
      for s in jsondecode(aws_s3_bucket_policy.objects.policy).Statement :
      s.Effect == "Deny" &&
      try(s.Condition.Bool["aws:SecureTransport"], "") == "false"
    ])
    error_message = "Bucket policy must deny non-TLS requests (aws:SecureTransport == false)."
  }

  assert {
    condition = anytrue([
      for s in jsondecode(aws_s3_bucket_policy.objects.policy).Statement :
      s.Effect == "Deny" &&
      try(s.Condition.StringNotEquals["aws:SourceVpce"], "") == "vpce-0123456789abcdef0" &&
      toset(try(s.Condition.ArnNotEquals["aws:PrincipalArn"], [])) == toset(var.cluster_admin_principal_arns)
    ])
    error_message = "Bucket policy must deny requests outside the S3 VPC endpoint (exempting cluster admins)."
  }

  assert {
    condition = anytrue([
      for s in jsondecode(aws_s3_bucket_policy.objects.policy).Statement :
      s.Effect == "Deny" &&
      s.Action == "s3:PutObject" &&
      try(s.Condition.Null["s3:x-amz-server-side-encryption"], "") == "false" &&
      try(s.Condition.StringNotEquals["s3:x-amz-server-side-encryption"], "") == "aws:kms" &&
      !contains(keys(s.Condition), "StringNotEqualsIfExists")
    ])
    error_message = "Bucket policy must deny explicit non-KMS PutObject headers while allowing omitted headers (bucket-default SSE-KMS)."
  }

  assert {
    condition = (
      length(jsondecode(aws_iam_role.repos_tenant.assume_role_policy).Statement) == 1 &&
      jsondecode(aws_iam_role.repos_tenant.assume_role_policy).Statement[0].Effect == "Allow" &&
      jsondecode(aws_iam_role.repos_tenant.assume_role_policy).Statement[0].Principal.AWS == "arn:aws:iam::111111111111:role/intent-staging-repos" &&
      toset(jsondecode(aws_iam_role.repos_tenant.assume_role_policy).Statement[0].Action) == toset(["sts:AssumeRole", "sts:TagSession"]) &&
      try(jsondecode(aws_iam_role.repos_tenant.assume_role_policy).Statement[0].Condition.StringLike["aws:RequestTag/tenant"], "") == "?*" &&
      toset(try(jsondecode(aws_iam_role.repos_tenant.assume_role_policy).Statement[0].Condition.StringNotLike["aws:RequestTag/tenant"], [])) == toset(["*/*", "*..*"]) &&
      toset(try(jsondecode(aws_iam_role.repos_tenant.assume_role_policy).Statement[0].Condition["ForAllValues:StringEquals"]["aws:TagKeys"], [])) == toset(["tenant"])
    )
    error_message = "repos-tenant trust policy must allow only the repos IRSA base role with a safe, required tenant session tag."
  }

  assert {
    condition = (
      length(jsondecode(aws_iam_role_policy.repos_assume_tenant.policy).Statement) == 1 &&
      toset(jsondecode(aws_iam_role_policy.repos_assume_tenant.policy).Statement[0].Action) == toset(["sts:AssumeRole", "sts:TagSession"]) &&
      jsondecode(aws_iam_role_policy.repos_assume_tenant.policy).Statement[0].Effect == "Allow" &&
      try(jsondecode(aws_iam_role_policy.repos_assume_tenant.policy).Statement[0].Condition.StringLike["aws:RequestTag/tenant"], "") == "?*" &&
      toset(try(jsondecode(aws_iam_role_policy.repos_assume_tenant.policy).Statement[0].Condition.StringNotLike["aws:RequestTag/tenant"], [])) == toset(["*/*", "*..*"]) &&
      toset(try(jsondecode(aws_iam_role_policy.repos_assume_tenant.policy).Statement[0].Condition["ForAllValues:StringEquals"]["aws:TagKeys"], [])) == toset(["tenant"])
    )
    error_message = "Base IRSA role may only call sts:AssumeRole and sts:TagSession with a safe, required tenant session tag."
  }

  assert {
    condition     = length(jsondecode(aws_iam_role_policy.repos_tenant.policy).Statement) == 3
    error_message = "repos-tenant policy must have exactly 3 statements (TenantRepoObjects, TenantRepoListBucket, BucketKey) so no extra kind or wildcard grant can be added."
  }

  assert {
    condition = anytrue([
      for s in jsondecode(aws_iam_role_policy.repos_tenant.policy).Statement :
      s.Effect == "Allow" &&
      toset(s.Action) == toset(["s3:GetObject", "s3:PutObject", "s3:DeleteObject", "s3:AbortMultipartUpload"]) &&
      toset(s.Resource) == toset(["arn:aws:s3:::intent-staging-objects/tenants/$${aws:PrincipalTag/tenant}/repos/*"])
    ])
    error_message = "repos-tenant must scope S3 object access strictly to arn:aws:s3:::intent-staging-objects/tenants/$${aws:PrincipalTag/tenant}/repos/*."
  }

  assert {
    condition = anytrue([
      for s in jsondecode(aws_iam_role_policy.repos_tenant.policy).Statement :
      s.Effect == "Allow" &&
      toset(s.Action) == toset(["s3:ListBucket"]) &&
      toset(s.Resource) == toset(["arn:aws:s3:::intent-staging-objects"]) &&
      try(s.Condition.StringLike["s3:prefix"], "") == "tenants/$${aws:PrincipalTag/tenant}/repos/*"
    ])
    error_message = "repos-tenant must scope s3:ListBucket on the bucket ARN to prefix tenants/$${aws:PrincipalTag/tenant}/repos/*."
  }

  assert {
    condition = anytrue([
      for s in jsondecode(aws_iam_role_policy.repos_tenant.policy).Statement :
      s.Effect == "Allow" &&
      toset(s.Action) == toset(["kms:GenerateDataKey", "kms:Decrypt"]) &&
      toset(s.Resource) == toset(["arn:aws:kms:us-east-2:111111111111:key/00000000-0000-0000-0000-000000000000"]) &&
      try(s.Condition.StringEquals["kms:ViaService"], "") == "s3.us-east-2.amazonaws.com"
    ])
    error_message = "repos-tenant must allow kms:GenerateDataKey and kms:Decrypt strictly on the objects bucket KMS key via S3."
  }

  assert {
    condition = (
      output.objects_bucket_name == "intent-staging-objects" &&
      output.objects_bucket_arn == "arn:aws:s3:::intent-staging-objects" &&
      output.objects_kms_key_arn == "arn:aws:kms:us-east-2:111111111111:key/00000000-0000-0000-0000-000000000000"
    )
    error_message = "Stack outputs must expose objects_bucket_name, objects_bucket_arn, and objects_kms_key_arn."
  }
}
