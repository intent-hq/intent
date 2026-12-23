variable "environment" {
  description = "Environment name. Prefixes resource names and the Secrets Manager path (intent/<environment>/...)."
  type        = string

  validation {
    condition     = can(regex("^[a-z][a-z0-9-]{1,11}$", var.environment))
    error_message = "environment must be 2-12 lowercase letters, digits or dashes, starting with a letter (IAM and load balancer name limits)."
  }
}

variable "region" {
  description = "AWS region. Must match the PlanetScale databases' region (us-east-2)."
  type        = string
  default     = "us-east-2"
}

# --- Network -----------------------------------------------------------------

variable "vpc_cidr" {
  description = "VPC CIDR. Private subnets are /19s so the VPC CNI has room for pod IPs."
  type        = string
  default     = "10.40.0.0/16"
}

variable "az_count" {
  description = "How many availability zones to spread subnets and nodes over (3 keeps one NATS node per zone)."
  type        = number
  default     = 3

  validation {
    condition     = var.az_count >= 2 && var.az_count <= 4
    error_message = "az_count must be between 2 and 4."
  }
}

variable "single_nat_gateway" {
  description = "Use one NAT gateway for all zones (cheaper, one zone is a single point of egress failure). Set false for one per zone."
  type        = bool
  default     = true
}

variable "planetscale_endpoint_services" {
  description = <<-EOT
    PlanetScale AWS PrivateLink endpoint services, keyed by a short name. Each
    creates one interface VPC endpoint that admits ports 5432 (direct, for
    migrations) and 6432 (pooler, for app traffic) from the nodes. The service
    name comes from the PlanetScale dashboard. Neki and the unsharded account
    database share one entry when PlanetScale gives them the same regional
    service name (AWS allows one private-DNS endpoint per service per VPC).
  EOT
  type = map(object({
    service_name        = string
    private_dns_enabled = optional(bool, true)
  }))
  default = {}

  validation {
    condition     = alltrue([for s in values(var.planetscale_endpoint_services) : can(regex("^com\\.amazonaws\\.vpce\\.[a-z0-9-]+\\.vpce-svc-[0-9a-f]+$", s.service_name))])
    error_message = "Each service_name must look like com.amazonaws.vpce.<region>.vpce-svc-<id>."
  }

  validation {
    condition     = length(distinct([for s in values(var.planetscale_endpoint_services) : s.service_name])) == length(var.planetscale_endpoint_services)
    error_message = "Each PlanetScale endpoint service may appear once; share one entry between databases that use the same service."
  }
}

# --- Cluster -----------------------------------------------------------------

variable "kubernetes_version" {
  description = "EKS Kubernetes version."
  type        = string
  default     = "1.35"
}

variable "cluster_endpoint_public_access_cidrs" {
  description = "CIDRs allowed to reach the public EKS API endpoint. IAM still authenticates every call; narrow this to operator networks where possible."
  type        = list(string)
  default     = ["0.0.0.0/0"]
}

variable "cluster_admin_principal_arns" {
  description = <<-EOT
    IAM role or user ARNs given EKS cluster-admin (access entries) and admin of
    the cluster's KMS key. Must include the role that runs plan and apply: the
    Helm releases reach the cluster with that identity.
  EOT
  type        = list(string)

  validation {
    condition     = length(var.cluster_admin_principal_arns) > 0 && alltrue([for a in var.cluster_admin_principal_arns : can(regex("^arn:aws[a-z-]*:iam::[0-9]{12}:(role|user)/", a))])
    error_message = "List at least one IAM role or user ARN (the role that runs apply)."
  }

  validation {
    condition     = alltrue([for a in var.cluster_admin_principal_arns : !strcontains(a, "REPLACE")])
    error_message = "Replace the placeholder in cluster_admin_principal_arns with the real admin role ARNs."
  }
}

variable "node_instance_types" {
  description = "Instance types for the managed node group."
  type        = list(string)
  default     = ["m7i.xlarge"]
}

variable "node_min_size" {
  description = "Minimum node count. Keep at least one node per zone for the 3-node NATS cluster."
  type        = number
  default     = 3
}

variable "node_desired_size" {
  description = "Desired node count at creation. Later changes are ignored by the EKS module so an autoscaler can own it."
  type        = number
  default     = 3
}

variable "node_max_size" {
  description = "Maximum node count."
  type        = number
  default     = 6
}

# --- Public endpoints and DNS -------------------------------------------------

variable "cloud_zone_name" {
  description = <<-EOT
    Route53 zone holding the tenant wildcard *.<cloud_domain>. Staging:
    staging.intentapp.dev (shared with accounts). Production: cloud.intentapp.dev,
    delegated from Cloudflare on its own.
  EOT
  type        = string
}

variable "accounts_zone_name" {
  description = <<-EOT
    Route53 zone holding <accounts_domain>. May equal cloud_zone_name (one zone,
    one delegation). Production: accounts.intentapp.dev, delegated on its own.
  EOT
  type        = string
}

variable "create_dns_zones" {
  description = "Create the zones as new public hosted zones (then delegate each with the name_servers output). False looks up existing zones."
  type        = bool
  default     = true
}

variable "cloud_domain" {
  description = "Tenant domain. *.<cloud_domain> points at the router NLB, e.g. cloud.staging.intentapp.dev."
  type        = string
}

variable "accounts_domain" {
  description = "Account API host name behind the ALB, e.g. accounts.staging.intentapp.dev."
  type        = string
}

variable "router_port" {
  description = "Port the intentd-router pods listen on for public TLS (INTENTD_ROUTER_PORT, default 5191)."
  type        = number
  default     = 5191
}

variable "router_ingress_cidrs" {
  description = "Client CIDRs allowed to reach TCP 443 on the router NLB."
  type        = list(string)
  default     = ["0.0.0.0/0"]
}

variable "accounts_port" {
  description = "Port the intentd-accounts pods listen on (INTENTD_ACCOUNTS_LISTEN=0.0.0.0:<port>)."
  type        = number
  default     = 8080
}

variable "accounts_alb_idle_timeout" {
  description = <<-EOT
    ALB idle timeout in seconds (AWS default 60). It counts silence on a
    connection, including the wait for a response, so it should exceed the
    slowest handler: an OAuth callback makes provider calls of up to 10 s each
    (PROVIDER_TIMEOUT in crate intent-accounts). Slow-header clients are handled by
    the ALB, which buffers request headers, and by WAF. It must stay below
    accounts_server_keepalive_idle_seconds (checked at plan).
  EOT
  type        = number
  default     = 60

  validation {
    condition     = var.accounts_alb_idle_timeout >= 1 && var.accounts_alb_idle_timeout <= 4000
    error_message = "accounts_alb_idle_timeout must be 1-4000 s."
  }
}

variable "accounts_server_keepalive_idle_seconds" {
  description = <<-EOT
    How long the deployed intentd-accounts version keeps an idle keep-alive
    connection open, in seconds: INTENTD_ACCOUNTS_KEEP_ALIVE_IDLE_SECS, default
    75 s from intentd ff3e454f (#4602) on. Older versions close idle
    connections after their 10 s header read timeout. The ALB idle timeout must
    be lower, or the ALB can send a request on a connection the server just
    closed (a 502). Set this from the intentd-accounts version you deploy; plan
    refuses an ALB idle timeout that is not lower.
  EOT
  type        = number

  validation {
    condition     = var.accounts_server_keepalive_idle_seconds >= 2
    error_message = "accounts_server_keepalive_idle_seconds must be at least 2 s."
  }
}

variable "waf_rate_limit_per_ip" {
  description = "Requests per client IP per 5 minutes across the whole accounts ALB before WAF blocks."
  type        = number
  default     = 2000
}

variable "waf_auth_rate_limit_per_ip" {
  description = "Requests per client IP per 5 minutes to /v1/auth/<provider>/start and /v1/auth/<provider>/callback before WAF blocks."
  type        = number
  default     = 100
}

variable "load_balancer_deletion_protection" {
  description = "Deletion protection on the NLB and ALB. The destroy runbook turns it off first."
  type        = bool
  default     = true
}

# --- Secrets -----------------------------------------------------------------

variable "secret_names" {
  description = <<-EOT
    Secrets Manager secrets to create under intent/<environment>/. Terraform
    creates empty containers only; an operator puts each value (README.md).
    External Secrets reads them into the cluster.
  EOT
  type        = list(string)
  default = [
    "ghcr-pull",
    "internal-ca",
    "server-keyring",
    "nats-creds",
    "neki-pooler-url",
    "neki-direct-url",
    "neki-provisioner-url",
    "accounts-db-pooler-url",
    "accounts-db-direct-url",
    "accounts-oauth",
    "accounts-signing-keys",
  ]

  validation {
    condition     = alltrue([for n in var.secret_names : can(regex("^[a-z0-9][a-z0-9-]*$", n))])
    error_message = "Secret names must be lowercase letters, digits and dashes."
  }
}

variable "secret_recovery_window_days" {
  description = "Days a deleted secret stays recoverable. 0 deletes at once (lets a destroyed stack be recreated with the same names)."
  type        = number
  default     = 7
}

# --- Cluster add-ons ---------------------------------------------------------

variable "aws_load_balancer_controller_chart_version" {
  description = "aws-load-balancer-controller Helm chart version (https://aws.github.io/eks-charts)."
  type        = string
  default     = "3.8.0"
}

variable "external_secrets_chart_version" {
  description = "external-secrets Helm chart version (https://charts.external-secrets.io)."
  type        = string
  default     = "3.0.0"
}

variable "cert_manager_chart_version" {
  description = "cert-manager Helm chart version (https://charts.jetstack.io)."
  type        = string
  default     = "v1.21.4"
}

variable "reloader_chart_version" {
  description = "Stakater Reloader Helm chart version (https://stakater.github.io/stakater-charts)."
  type        = string
  default     = "2.2.21"
}

# --- Repository service ------------------------------------------------------

variable "repos_namespace" {
  description = "Kubernetes namespace where the intentd Helm chart runs intentd-repos (for IRSA trust)."
  type        = string
  default     = "intentd"
}

variable "repos_service_account" {
  description = "Kubernetes ServiceAccount name for intentd-repos (for IRSA trust)."
  type        = string
  default     = "intentd-repos"
}

# --- Server object storage ---------------------------------------------------

variable "server_namespace" {
  description = "Kubernetes namespace where the intentd Helm chart runs intentd-server (for IRSA trust)."
  type        = string
  default     = "intentd"
}

variable "server_service_account" {
  description = "Kubernetes ServiceAccount name for intentd-server (for IRSA trust)."
  type        = string
  default     = "intentd-server"
}

variable "extra_tags" {
  description = "Extra tags for every resource."
  type        = map(string)
  default     = {}
}
