# Plan-time checks for the server object-storage IAM boundary (repos.tf, A7 §5):
# two-role IRSA -> server-tenant STS session-tag boundary scoped strictly to
# attachments, note-assets, apps, and script-output (no access to repos/).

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

run "server_objects_iam" {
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
    target          = aws_iam_role.server_tenant
    override_during = plan
    values = {
      arn  = "arn:aws:iam::111111111111:role/intent-staging-server-tenant"
      name = "intent-staging-server-tenant"
    }
  }

  override_module {
    target          = module.server_irsa
    override_during = plan
    outputs = {
      arn  = "arn:aws:iam::111111111111:role/intent-staging-server"
      name = "intent-staging-server"
    }
  }

  assert {
    condition = (
      aws_iam_role.server_tenant.name == "intent-staging-server-tenant" &&
      aws_iam_role.server_tenant.max_session_duration == 3600 &&
      aws_iam_role_policy.server_assume_tenant.role == "intent-staging-server" &&
      aws_iam_role_policy.server_tenant.role == "intent-staging-server-tenant"
    )
    error_message = "server-tenant must keep a 1 h max session and each inline policy must attach to its own server role."
  }

  assert {
    condition = (
      length(jsondecode(aws_iam_role.server_tenant.assume_role_policy).Statement) == 1 &&
      jsondecode(aws_iam_role.server_tenant.assume_role_policy).Statement[0].Effect == "Allow" &&
      jsondecode(aws_iam_role.server_tenant.assume_role_policy).Statement[0].Principal.AWS == "arn:aws:iam::111111111111:role/intent-staging-server" &&
      toset(jsondecode(aws_iam_role.server_tenant.assume_role_policy).Statement[0].Action) == toset(["sts:AssumeRole", "sts:TagSession"]) &&
      try(jsondecode(aws_iam_role.server_tenant.assume_role_policy).Statement[0].Condition.StringLike["aws:RequestTag/tenant"], "") == "?*" &&
      toset(try(jsondecode(aws_iam_role.server_tenant.assume_role_policy).Statement[0].Condition.StringNotLike["aws:RequestTag/tenant"], [])) == toset(["*/*", "*..*"]) &&
      toset(try(jsondecode(aws_iam_role.server_tenant.assume_role_policy).Statement[0].Condition["ForAllValues:StringEquals"]["aws:TagKeys"], [])) == toset(["tenant"])
    )
    error_message = "server-tenant trust policy must allow only the server IRSA base role with a safe, required tenant session tag."
  }

  assert {
    condition = (
      length(jsondecode(aws_iam_role_policy.server_assume_tenant.policy).Statement) == 1 &&
      jsondecode(aws_iam_role_policy.server_assume_tenant.policy).Statement[0].Effect == "Allow" &&
      toset(jsondecode(aws_iam_role_policy.server_assume_tenant.policy).Statement[0].Action) == toset(["sts:AssumeRole", "sts:TagSession"]) &&
      jsondecode(aws_iam_role_policy.server_assume_tenant.policy).Statement[0].Resource == "arn:aws:iam::111111111111:role/intent-staging-server-tenant" &&
      try(jsondecode(aws_iam_role_policy.server_assume_tenant.policy).Statement[0].Condition.StringLike["aws:RequestTag/tenant"], "") == "?*" &&
      toset(try(jsondecode(aws_iam_role_policy.server_assume_tenant.policy).Statement[0].Condition.StringNotLike["aws:RequestTag/tenant"], [])) == toset(["*/*", "*..*"]) &&
      toset(try(jsondecode(aws_iam_role_policy.server_assume_tenant.policy).Statement[0].Condition["ForAllValues:StringEquals"]["aws:TagKeys"], [])) == toset(["tenant"])
    )
    error_message = "Server base IRSA role may only call sts:AssumeRole and sts:TagSession on server-tenant with a safe, required tenant session tag."
  }

  assert {
    condition     = length(jsondecode(aws_iam_role_policy.server_tenant.policy).Statement) == 3
    error_message = "server-tenant policy must have exactly 3 statements (TenantServerObjects, TenantServerListBucket, BucketKey) so no extra kind or wildcard grant can be added."
  }

  assert {
    condition = anytrue([
      for s in jsondecode(aws_iam_role_policy.server_tenant.policy).Statement :
      s.Effect == "Allow" &&
      toset(s.Action) == toset(["s3:GetObject", "s3:PutObject", "s3:DeleteObject", "s3:AbortMultipartUpload"]) &&
      toset(s.Resource) == toset([
        "arn:aws:s3:::intent-staging-objects/tenants/$${aws:PrincipalTag/tenant}/attachments/*",
        "arn:aws:s3:::intent-staging-objects/tenants/$${aws:PrincipalTag/tenant}/note-assets/*",
        "arn:aws:s3:::intent-staging-objects/tenants/$${aws:PrincipalTag/tenant}/apps/*",
        "arn:aws:s3:::intent-staging-objects/tenants/$${aws:PrincipalTag/tenant}/script-output/*",
      ])
    ])
    error_message = "server-tenant must scope S3 object access strictly to attachments, note-assets, apps, and script-output under tenants/$${aws:PrincipalTag/tenant}/."
  }

  assert {
    condition = anytrue([
      for s in jsondecode(aws_iam_role_policy.server_tenant.policy).Statement :
      s.Effect == "Allow" &&
      toset(s.Action) == toset(["s3:ListBucket"]) &&
      toset(s.Resource) == toset(["arn:aws:s3:::intent-staging-objects"]) &&
      toset(try(s.Condition.StringLike["s3:prefix"], [])) == toset([
        "tenants/$${aws:PrincipalTag/tenant}/attachments/*",
        "tenants/$${aws:PrincipalTag/tenant}/note-assets/*",
        "tenants/$${aws:PrincipalTag/tenant}/apps/*",
        "tenants/$${aws:PrincipalTag/tenant}/script-output/*",
      ])
    ])
    error_message = "server-tenant must scope s3:ListBucket on the bucket ARN strictly to the four server object prefixes."
  }

  assert {
    condition     = !strcontains(aws_iam_role_policy.server_tenant.policy, "/repos/")
    error_message = "server-tenant policy must never reference or grant access to repos/."
  }

  assert {
    condition = anytrue([
      for s in jsondecode(aws_iam_role_policy.server_tenant.policy).Statement :
      s.Effect == "Allow" &&
      toset(s.Action) == toset(["kms:GenerateDataKey", "kms:Decrypt"]) &&
      toset(s.Resource) == toset(["arn:aws:kms:us-east-2:111111111111:key/00000000-0000-0000-0000-000000000000"]) &&
      try(s.Condition.StringEquals["kms:ViaService"], "") == "s3.us-east-2.amazonaws.com"
    ])
    error_message = "server-tenant must allow kms:GenerateDataKey and kms:Decrypt strictly on the objects bucket KMS key via S3."
  }

  assert {
    condition = (
      output.server_role_arn == "arn:aws:iam::111111111111:role/intent-staging-server" &&
      output.server_tenant_role_arn == "arn:aws:iam::111111111111:role/intent-staging-server-tenant"
    )
    error_message = "Stack outputs must expose server_role_arn and server_tenant_role_arn."
  }
}
