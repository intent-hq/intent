output "name_servers" {
  description = "Name servers of each created zone, by zone name. Add them as NS records for that name in Cloudflare (README.md, step 2). Empty when the zones already existed."
  value       = { for n, z in aws_route53_zone.this : n => z.name_servers }
}

output "cloud_zone_id" {
  description = "Route53 zone id holding the tenant wildcard (cert-manager Route53 solver)."
  value       = local.cloud_zone.id
}

output "accounts_zone_id" {
  description = "Route53 zone id holding the accounts record."
  value       = local.accounts_zone.id
}

output "cluster_name" {
  description = "EKS cluster name (aws eks update-kubeconfig --name <this>)."
  value       = module.eks.cluster_name
}

output "cluster_endpoint" {
  description = "EKS API endpoint."
  value       = module.eks.cluster_endpoint
}

output "region" {
  description = "AWS region of the stack."
  value       = var.region
}

output "vpc_id" {
  description = "VPC id."
  value       = module.vpc.vpc_id
}

output "router_target_group_arn" {
  description = "Target group for router pods (TargetGroupBinding in the server Helm chart, port router_port)."
  value       = aws_lb_target_group.router.arn
}

output "accounts_target_group_arn" {
  description = "Target group for intentd-accounts pods (TargetGroupBinding in the server Helm chart, port accounts_port)."
  value       = aws_lb_target_group.accounts.arn
}

output "router_nlb_dns_name" {
  description = "Router NLB DNS name (the wildcard record aliases it)."
  value       = aws_lb.router.dns_name
}

output "accounts_alb_dns_name" {
  description = "Accounts ALB DNS name."
  value       = aws_lb.accounts.dns_name
}

output "cloud_domain" {
  description = "Tenant domain; tenants are <tenant_id>.<cloud_domain>."
  value       = var.cloud_domain
}

output "accounts_url" {
  description = "Public account API base URL (INTENTD_ACCOUNTS_PUBLIC_URL)."
  value       = "https://${var.accounts_domain}/"
}

output "secret_arns" {
  description = "Secrets Manager secret ARNs by short name. Values are put by an operator."
  value       = { for k, s in aws_secretsmanager_secret.this : k => s.arn }
}

output "secrets_manager_prefix" {
  description = "Secrets Manager name prefix for this stack's secrets (ExternalSecret remoteRef keys)."
  value       = local.secret_prefix
}

output "external_secrets_role_arn" {
  description = "IRSA role of the external-secrets service account (for the ClusterSecretStore in the server Helm chart)."
  value       = module.external_secrets_irsa.arn
}

output "cert_manager_role_arn" {
  description = "IRSA role for cert-manager DNS-01 (router wildcard cert): may only write _acme-challenge.<cloud_domain> TXT in this zone."
  value       = module.cert_manager_irsa.arn
}

output "planetscale_endpoint_dns" {
  description = "DNS entries of each PlanetScale PrivateLink endpoint, by key."
  value       = { for k, e in aws_vpc_endpoint.planetscale : k => e.dns_entry }
}

output "objects_bucket_name" {
  description = "Shared S3 bucket storing per-tenant objects under tenants/<tenant>/<kind>/... (repos.bucket and server.objects.bucket in the server Helm chart)."
  value       = aws_s3_bucket.objects.bucket
}

output "objects_bucket_arn" {
  description = "ARN of the shared per-tenant object bucket."
  value       = aws_s3_bucket.objects.arn
}

output "objects_kms_key_arn" {
  description = "KMS key ARN encrypting the shared per-tenant object bucket (repos.kmsKeyArn and server.objects.kmsKeyArn in the server Helm chart)."
  value       = aws_kms_key.objects.arn
}

output "repos_role_arn" {
  description = "IRSA base role ARN for the intentd-repos ServiceAccount (repos.serviceAccount.roleArn in the server Helm chart)."
  value       = module.repos_irsa.arn
}

output "repos_tenant_role_arn" {
  description = "Per-tenant STS role ARN assumed by intentd-repos with session tag tenant=<id> (repos.tenantRoleArn in the server Helm chart)."
  value       = aws_iam_role.repos_tenant.arn
}

output "server_role_arn" {
  description = "IRSA base role ARN for the intentd-server ServiceAccount (server.serviceAccount.roleArn in the server Helm chart)."
  value       = module.server_irsa.arn
}

output "server_tenant_role_arn" {
  description = "Per-tenant STS role ARN assumed by intentd-server with session tag tenant=<id> (server.objects.tenantRoleArn in the server Helm chart)."
  value       = aws_iam_role.server_tenant.arn
}

output "s3_vpc_endpoint_id" {
  description = "S3 gateway VPC endpoint ID attached to the private route tables."
  value       = aws_vpc_endpoint.s3.id
}
