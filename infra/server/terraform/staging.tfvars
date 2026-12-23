# Staging stack: us-east-2, next to the PlanetScale databases (PrivateLink).
environment = "staging"
region      = "us-east-2"

# EKS cluster-admin and cluster KMS key admins. Must include the role that runs
# plan and apply. ARNs are not secret; replace the placeholder in a PR before
# the first plan.
cluster_admin_principal_arns = [
  "arn:aws:iam::111111111111:role/REPLACE-intent-staging-admin",
]

# One Route53 zone for both names, delegated once from Cloudflare.
cloud_zone_name    = "staging.intentapp.dev"
accounts_zone_name = "staging.intentapp.dev"
create_dns_zones   = true
cloud_domain       = "cloud.staging.intentapp.dev"
accounts_domain    = "accounts.staging.intentapp.dev"

# Fill in from the PlanetScale dashboard (Settings -> Private connections)
# before the first apply that should reach the databases. One entry per
# distinct endpoint service name; Neki and the account database share one
# when PlanetScale shows the same service for both.
planetscale_endpoint_services = {
  # planetscale = { service_name = "com.amazonaws.vpce.us-east-2.vpce-svc-XXXXXXXXXXXXXXXXX" }
}

# Staging may be torn down and rebuilt; secrets are deleted at once so the
# same names can be recreated.
secret_recovery_window_days = 0

# Keep-alive idle of the intentd-accounts version deployed (README.md,
# Timeouts). 75 s is the server default (INTENTD_ACCOUNTS_KEEP_ALIVE_IDLE_SECS)
# from intentd ff3e454f (#4602) on; deploy that commit's images or later.
# Older images close idle connections after 10 s: set 10 here for them, and
# plan refuses the 60 s ALB idle timeout.
accounts_server_keepalive_idle_seconds = 75
