# Staging stack: us-east-2, next to the PlanetScale databases (PrivateLink).
environment = "staging"
region      = "us-east-2"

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
