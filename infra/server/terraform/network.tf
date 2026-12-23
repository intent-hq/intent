module "vpc" {
  source  = "terraform-aws-modules/vpc/aws"
  version = "6.9.0"

  name = local.name
  cidr = var.vpc_cidr
  azs  = local.azs

  # /19 private subnets (8k addresses each) for nodes and pod IPs; /24 public
  # subnets for the load balancers and NAT gateways.
  private_subnets = [for i in range(var.az_count) : cidrsubnet(var.vpc_cidr, 3, i)]
  public_subnets  = [for i in range(var.az_count) : cidrsubnet(var.vpc_cidr, 8, 200 + i)]

  enable_nat_gateway     = true
  single_nat_gateway     = var.single_nat_gateway
  one_nat_gateway_per_az = !var.single_nat_gateway

  enable_dns_hostnames = true
  enable_dns_support   = true

  # Terraform owns both load balancers, so these tags are informational; they
  # keep the subnets discoverable if a Service of type LoadBalancer is ever used.
  public_subnet_tags  = { "kubernetes.io/role/elb" = "1" }
  private_subnet_tags = { "kubernetes.io/role/internal-elb" = "1" }

  enable_flow_log                                 = true
  create_flow_log_cloudwatch_log_group            = true
  create_flow_log_cloudwatch_iam_role             = true
  flow_log_cloudwatch_log_group_retention_in_days = 30
  flow_log_max_aggregation_interval               = 600
}

# --- PlanetScale over PrivateLink --------------------------------------------
# Both databases (Neki for tenant data, unsharded Postgres for accounts) are
# reached through interface endpoints, never over the public internet. All Neki
# connections use port 5432 (Neki routers pool natively); unsharded PlanetScale
# Postgres uses 5432 for direct connections (migrations need a session for
# pg_advisory_lock) and 6432 for PgBouncer transaction-mode app traffic.

resource "aws_security_group" "planetscale" {
  count = length(var.planetscale_endpoint_services) > 0 ? 1 : 0

  name_prefix = "${local.name}-planetscale-"
  description = "PlanetScale PrivateLink endpoints: Postgres direct (5432) and pooler (6432) from EKS nodes"
  vpc_id      = module.vpc.vpc_id

  lifecycle {
    create_before_destroy = true
  }
}

resource "aws_vpc_security_group_ingress_rule" "planetscale" {
  for_each = length(var.planetscale_endpoint_services) > 0 ? { direct = 5432, pooler = 6432 } : {}

  security_group_id            = aws_security_group.planetscale[0].id
  description                  = "Postgres ${each.key} port from EKS nodes"
  referenced_security_group_id = module.eks.node_security_group_id
  ip_protocol                  = "tcp"
  from_port                    = each.value
  to_port                      = each.value
}

resource "aws_vpc_endpoint" "planetscale" {
  for_each = var.planetscale_endpoint_services

  vpc_id              = module.vpc.vpc_id
  service_name        = each.value.service_name
  vpc_endpoint_type   = "Interface"
  subnet_ids          = module.vpc.private_subnets
  security_group_ids  = [aws_security_group.planetscale[0].id]
  private_dns_enabled = each.value.private_dns_enabled

  tags = { Name = "${local.name}-planetscale-${each.key}" }
}
