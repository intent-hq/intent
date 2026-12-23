module "eks" {
  source  = "terraform-aws-modules/eks/aws"
  version = "21.30.2"

  name               = local.name
  kubernetes_version = var.kubernetes_version

  vpc_id     = module.vpc.vpc_id
  subnet_ids = module.vpc.private_subnets

  # Operators reach the API with kubectl over the public endpoint (IAM
  # authenticated); nodes use the private endpoint.
  endpoint_public_access       = true
  endpoint_public_access_cidrs = var.cluster_endpoint_public_access_cidrs
  endpoint_private_access      = true

  enable_irsa = true

  # Every admin, including whoever runs apply, is listed explicitly. The
  # creator entry would follow whoever ran apply last and replace the previous
  # one (or clash with a listed principal).
  enable_cluster_creator_admin_permissions = false
  kms_key_administrators                   = var.cluster_admin_principal_arns

  access_entries = {
    for i, arn in var.cluster_admin_principal_arns : "admin-${i}" => {
      principal_arn = arn
      policy_associations = {
        admin = {
          policy_arn   = "arn:${local.partition}:eks::aws:cluster-access-policy/AmazonEKSClusterAdminPolicy"
          access_scope = { type = "cluster" }
        }
      }
    }
  }

  addons = {
    vpc-cni = {
      before_compute = true
      # Enforce Kubernetes NetworkPolicies on the internal server, accounts and
      # repos ports (infra/server/helm/intentd/values.yaml, networkPolicy.enabled).
      configuration_values = jsonencode({
        enableNetworkPolicy = "true"
      })
    }
    kube-proxy = {}
    coredns    = {}
  }

  eks_managed_node_groups = {
    default = {
      ami_type       = "AL2023_x86_64_STANDARD"
      instance_types = var.node_instance_types
      capacity_type  = "ON_DEMAND"

      min_size     = var.node_min_size
      max_size     = var.node_max_size
      desired_size = var.node_desired_size

      # Pods cannot reach the instance metadata service (hop limit 1, the
      # module default), so every AWS call from a pod goes through IRSA.
      metadata_options = {
        http_endpoint               = "enabled"
        http_tokens                 = "required"
        http_put_response_hop_limit = 1
      }

      # Rolling node updates replace one node at a time; servers drain and
      # hand off on SIGTERM (pod grace >= 60 s).
      update_config = {
        max_unavailable = 1
      }
    }
  }
}
