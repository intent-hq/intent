# intentapp.dev is on Cloudflare. This stack creates Route53 zones for the
# names it serves and outputs their name servers; a person delegates each zone
# once with NS records in Cloudflare (README.md, step 2). Staging puts both
# names in one zone (staging.intentapp.dev); production can delegate
# cloud.intentapp.dev and accounts.intentapp.dev as two zones.

locals {
  zone_names = toset([var.cloud_zone_name, var.accounts_zone_name])
}

resource "aws_route53_zone" "this" {
  for_each = var.create_dns_zones ? local.zone_names : toset([])

  name          = each.value
  comment       = "Intent ${var.environment} server stack"
  force_destroy = false
}

data "aws_route53_zone" "existing" {
  for_each = var.create_dns_zones ? toset([]) : local.zone_names

  name         = each.value
  private_zone = false
}

locals {
  zones = var.create_dns_zones ? {
    for n, z in aws_route53_zone.this : n => { id = z.zone_id, arn = z.arn }
    } : {
    for n, z in data.aws_route53_zone.existing : n => { id = z.zone_id, arn = z.arn }
  }
  cloud_zone    = local.zones[var.cloud_zone_name]
  accounts_zone = local.zones[var.accounts_zone_name]
}

resource "terraform_data" "dns_names_in_zones" {
  lifecycle {
    precondition {
      condition = (
        (var.cloud_domain == var.cloud_zone_name || endswith(var.cloud_domain, ".${var.cloud_zone_name}")) &&
        (var.accounts_domain == var.accounts_zone_name || endswith(var.accounts_domain, ".${var.accounts_zone_name}"))
      )
      error_message = "cloud_domain must be in cloud_zone_name and accounts_domain in accounts_zone_name."
    }
  }
}

# Tenants: <tenant_id>.<cloud_domain> -> router NLB.
resource "aws_route53_record" "cloud_wildcard" {
  zone_id = local.cloud_zone.id
  name    = "*.${var.cloud_domain}"
  type    = "A"

  alias {
    name                   = aws_lb.router.dns_name
    zone_id                = aws_lb.router.zone_id
    evaluate_target_health = true
  }
}

resource "aws_route53_record" "accounts" {
  zone_id = local.accounts_zone.id
  name    = var.accounts_domain
  type    = "A"

  alias {
    name                   = aws_lb.accounts.dns_name
    zone_id                = aws_lb.accounts.zone_id
    evaluate_target_health = true
  }
}

# --- ACM certificate for the accounts ALB ------------------------------------
# The tenant wildcard is not here: the router holds its own certificate
# (cert-manager DNS-01 with the role in addons.tf) so TLS ends at the router.

resource "aws_acm_certificate" "accounts" {
  domain_name       = var.accounts_domain
  validation_method = "DNS"

  lifecycle {
    create_before_destroy = true
  }
}

resource "aws_route53_record" "accounts_cert_validation" {
  # Keyed by the configured name, not by the certificate's validation options,
  # so for_each is known at plan time.
  for_each = toset([var.accounts_domain])

  zone_id         = local.accounts_zone.id
  name            = one([for o in aws_acm_certificate.accounts.domain_validation_options : o.resource_record_name if o.domain_name == each.key])
  type            = one([for o in aws_acm_certificate.accounts.domain_validation_options : o.resource_record_type if o.domain_name == each.key])
  records         = [one([for o in aws_acm_certificate.accounts.domain_validation_options : o.resource_record_value if o.domain_name == each.key])]
  ttl             = 60
  allow_overwrite = true
}

resource "aws_acm_certificate_validation" "accounts" {
  certificate_arn         = aws_acm_certificate.accounts.arn
  validation_record_fqdns = [for r in aws_route53_record.accounts_cert_validation : r.fqdn]
}
