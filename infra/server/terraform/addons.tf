# Cluster add-ons and the IRSA roles pods use. Pods cannot reach the instance
# metadata service (eks.tf), so these roles are their only AWS identity.

locals {
  oidc_provider = {
    provider_arn = module.eks.oidc_provider_arn
  }

  lbc_namespace                = "kube-system"
  lbc_service_account          = "aws-load-balancer-controller"
  eso_namespace                = "external-secrets"
  eso_service_account          = "external-secrets"
  cert_manager_namespace       = "cert-manager"
  cert_manager_service_account = "cert-manager"
  reloader_namespace           = "reloader"
}

# --- AWS Load Balancer Controller --------------------------------------------
# Terraform owns the NLB, the ALB and every security group rule, so the
# controller only registers and deregisters pod IPs in this stack's two target
# groups. The upstream TargetGroupBinding-only policy also grants security
# group ingress changes on every group in the account; this one does not, so a
# TargetGroupBinding must not set spec.networking.

data "aws_iam_policy_document" "lbc" {
  statement {
    sid = "Describe"
    actions = [
      "ec2:DescribeSecurityGroups",
      "ec2:DescribeInstances",
      "ec2:DescribeVpcs",
      "ec2:DescribeVpcPeeringConnections",
      "ec2:DescribeNetworkInterfaces",
      "ec2:DescribeSubnets",
      "elasticloadbalancing:DescribeTargetGroups",
      "elasticloadbalancing:DescribeTargetGroupAttributes",
      "elasticloadbalancing:DescribeTargetHealth",
    ]
    resources = ["*"]
  }

  statement {
    sid = "StackTargetGroups"
    actions = [
      "elasticloadbalancing:ModifyTargetGroup",
      "elasticloadbalancing:ModifyTargetGroupAttributes",
      "elasticloadbalancing:RegisterTargets",
      "elasticloadbalancing:DeregisterTargets",
    ]
    resources = [
      aws_lb_target_group.router.arn,
      aws_lb_target_group.accounts.arn,
    ]
  }
}

module "lbc_irsa" {
  source  = "terraform-aws-modules/iam/aws//modules/iam-role-for-service-accounts"
  version = "6.12.0"

  # IAM name prefixes are capped at 38 characters; keep role names short.
  name = "${local.name}-lbc"

  oidc_providers = {
    this = merge(local.oidc_provider, {
      namespace_service_accounts = ["${local.lbc_namespace}:${local.lbc_service_account}"]
    })
  }

  create_policy           = true
  source_policy_documents = [data.aws_iam_policy_document.lbc.json]
}

resource "helm_release" "aws_load_balancer_controller" {
  name       = "aws-load-balancer-controller"
  namespace  = local.lbc_namespace
  repository = "https://aws.github.io/eks-charts"
  chart      = "aws-load-balancer-controller"
  version    = var.aws_load_balancer_controller_chart_version

  values = [yamlencode({
    clusterName  = module.eks.cluster_name
    region       = var.region
    vpcId        = module.vpc.vpc_id
    replicaCount = 2
    serviceAccount = {
      create = true
      name   = local.lbc_service_account
      annotations = {
        "eks.amazonaws.com/role-arn" = module.lbc_irsa.arn
      }
    }
    # Only TargetGroupBindings: do not turn Services or Ingresses into new
    # load balancers.
    enableServiceMutatorWebhook = false
  })]

  depends_on = [module.eks]
}

# --- External Secrets --------------------------------------------------------

module "external_secrets_irsa" {
  source  = "terraform-aws-modules/iam/aws//modules/iam-role-for-service-accounts"
  version = "6.12.0"

  name = "${local.name}-eso"

  oidc_providers = {
    this = merge(local.oidc_provider, {
      namespace_service_accounts = ["${local.eso_namespace}:${local.eso_service_account}"]
    })
  }

  attach_external_secrets_policy        = true
  external_secrets_secrets_manager_arns = [for s in aws_secretsmanager_secret.this : s.arn]
  external_secrets_kms_key_arns         = [aws_kms_key.secrets.arn]
  external_secrets_ssm_parameter_arns   = []
}

resource "helm_release" "external_secrets" {
  name             = "external-secrets"
  namespace        = local.eso_namespace
  create_namespace = true
  repository       = "https://charts.external-secrets.io"
  chart            = "external-secrets"
  version          = var.external_secrets_chart_version

  values = [yamlencode({
    installCRDs = true
    serviceAccount = {
      create = true
      name   = local.eso_service_account
      annotations = {
        "eks.amazonaws.com/role-arn" = module.external_secrets_irsa.arn
      }
    }
  })]

  depends_on = [module.eks]
}

# --- cert-manager DNS-01 (router wildcard cert) -------------------------------
# Only the ACME challenge TXT record for the tenant wildcard, in this zone.

data "aws_iam_policy_document" "cert_manager" {
  statement {
    sid       = "GetChange"
    actions   = ["route53:GetChange"]
    resources = ["arn:${local.partition}:route53:::change/*"]
  }

  statement {
    sid       = "ChallengeRecordOnly"
    actions   = ["route53:ChangeResourceRecordSets"]
    resources = [local.cloud_zone.arn]

    condition {
      test     = "ForAllValues:StringEquals"
      variable = "route53:ChangeResourceRecordSetsNormalizedRecordNames"
      values   = ["_acme-challenge.${var.cloud_domain}"]
    }

    condition {
      test     = "ForAllValues:StringEquals"
      variable = "route53:ChangeResourceRecordSetsRecordTypes"
      values   = ["TXT"]
    }
  }

  statement {
    sid       = "ListZoneRecords"
    actions   = ["route53:ListResourceRecordSets"]
    resources = [local.cloud_zone.arn]
  }

  statement {
    sid       = "FindZone"
    actions   = ["route53:ListHostedZonesByName"]
    resources = ["*"]
  }
}

module "cert_manager_irsa" {
  source  = "terraform-aws-modules/iam/aws//modules/iam-role-for-service-accounts"
  version = "6.12.0"

  name = "${local.name}-certmgr"

  oidc_providers = {
    this = merge(local.oidc_provider, {
      namespace_service_accounts = ["${local.cert_manager_namespace}:${local.cert_manager_service_account}"]
    })
  }

  create_policy           = true
  source_policy_documents = [data.aws_iam_policy_document.cert_manager.json]
}

# cert-manager issues the internal mTLS certificates (a CA Issuer the server
# Helm chart creates) and the router's public wildcard certificate (ACME
# DNS-01 through the role above). The chart's Issuers and Certificates need
# these CRDs, so cert-manager is a cluster add-on, like External Secrets.
resource "helm_release" "cert_manager" {
  name             = "cert-manager"
  namespace        = local.cert_manager_namespace
  create_namespace = true
  repository       = "https://charts.jetstack.io"
  chart            = "cert-manager"
  version          = var.cert_manager_chart_version

  values = [yamlencode({
    crds = { enabled = true }
    serviceAccount = {
      create = true
      name   = local.cert_manager_service_account
      annotations = {
        "eks.amazonaws.com/role-arn" = module.cert_manager_irsa.arn
      }
    }
    # The projected IRSA token must be readable by the controller's user.
    securityContext = {
      fsGroup = 1001
    }
  })]

  depends_on = [module.eks]
}

# --- Reloader ----------------------------------------------------------------
# intentd reads its internal mTLS certificate only at start. When cert-manager
# renews one, Reloader rolls the Deployments that name the Secret in their
# secret.reloader.stakater.com/reload annotation (server Helm chart). The
# router's public wildcard certificate reloads in place and is not listed.

resource "helm_release" "reloader" {
  name             = "reloader"
  namespace        = local.reloader_namespace
  create_namespace = true
  repository       = "https://stakater.github.io/stakater-charts"
  chart            = "reloader"
  version          = var.reloader_chart_version

  values = [yamlencode({
    reloader = {
      # Only workloads that name a Secret in the annotation; never every
      # workload that mounts a changed Secret.
      autoReloadAll          = false
      readOnlyRootFileSystem = true
    }
  })]

  depends_on = [module.eks]
}
