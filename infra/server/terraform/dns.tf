# If the parent domain is not on Route53, this stack creates the staging zone
# and outputs its name servers for a human to delegate (README.md, step 2).

resource "aws_route53_zone" "this" {
  count = var.create_dns_zone ? 1 : 0

  name          = var.dns_zone_name
  comment       = "Intent ${var.environment} server stack"
  force_destroy = false
}

data "aws_route53_zone" "existing" {
  count = var.create_dns_zone ? 0 : 1

  name         = var.dns_zone_name
  private_zone = false
}

locals {
  zone_id  = var.create_dns_zone ? aws_route53_zone.this[0].zone_id : data.aws_route53_zone.existing[0].zone_id
  zone_arn = var.create_dns_zone ? aws_route53_zone.this[0].arn : data.aws_route53_zone.existing[0].arn
}

resource "terraform_data" "dns_names_in_zone" {
  lifecycle {
    precondition {
      condition     = endswith(var.cloud_domain, ".${var.dns_zone_name}") && endswith(var.accounts_domain, ".${var.dns_zone_name}")
      error_message = "cloud_domain and accounts_domain must both be inside dns_zone_name."
    }
  }
}

# Tenants: <tenant_id>.<cloud_domain> -> router NLB.
resource "aws_route53_record" "cloud_wildcard" {
  zone_id = local.zone_id
  name    = "*.${var.cloud_domain}"
  type    = "A"

  alias {
    name                   = aws_lb.router.dns_name
    zone_id                = aws_lb.router.zone_id
    evaluate_target_health = true
  }
}

resource "aws_route53_record" "accounts" {
  zone_id = local.zone_id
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
  for_each = {
    for o in aws_acm_certificate.accounts.domain_validation_options : o.domain_name => o
  }

  zone_id         = local.zone_id
  name            = each.value.resource_record_name
  type            = each.value.resource_record_type
  records         = [each.value.resource_record_value]
  ttl             = 60
  allow_overwrite = true
}

resource "aws_acm_certificate_validation" "accounts" {
  certificate_arn         = aws_acm_certificate.accounts.arn
  validation_record_fqdns = [for r in aws_route53_record.accounts_cert_validation : r.fqdn]
}
