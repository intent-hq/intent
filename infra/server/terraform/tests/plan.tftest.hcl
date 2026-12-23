# Plans the stack against mocked providers: no AWS credentials, nothing is
# created. Catches what `terraform validate` cannot, because it needs real
# variable values: name length limits, preconditions, for_each keys and
# module arguments. Run by check.sh (`terraform test`).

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
  accounts_server_keepalive_idle_seconds = 75
  cluster_admin_principal_arns           = ["arn:aws:iam::111111111111:role/intent-admin"]
  planetscale_endpoint_services = {
    planetscale = { service_name = "com.amazonaws.vpce.us-east-2.vpce-svc-0123456789abcdef0" }
  }
}

run "staging" {
  command = plan

  variables {
    environment        = "staging"
    cloud_zone_name    = "staging.intentapp.dev"
    accounts_zone_name = "staging.intentapp.dev"
    cloud_domain       = "cloud.staging.intentapp.dev"
    accounts_domain    = "accounts.staging.intentapp.dev"
  }

  assert {
    condition     = length(aws_route53_zone.this) == 1
    error_message = "Staging shares one zone between the tenant and accounts names."
  }

  assert {
    condition     = aws_lb_listener.router_tls_passthrough.protocol == "TCP" && aws_lb_listener.router_tls_passthrough.port == 443
    error_message = "The router listener must be TCP:443 passthrough; TLS ends at the router."
  }

  assert {
    condition     = aws_lb_target_group.router.target_type == "ip" && aws_lb_target_group.router.protocol == "TCP"
    error_message = "Router targets are pod IPs over TCP."
  }

  assert {
    condition = !one(aws_wafv2_web_acl.accounts.visibility_config).sampled_requests_enabled && alltrue([
      for r in aws_wafv2_web_acl.accounts.rule : !one(r.visibility_config).sampled_requests_enabled
    ])
    error_message = "WAF request sampling must stay off: samples ignore log redaction and would keep OAuth codes."
  }

  assert {
    condition     = aws_lb.accounts.idle_timeout == 60
    error_message = "The ALB idle timeout defaults to 60 s so slow OAuth callbacks are not cut off."
  }

  assert {
    condition     = toset([for r in aws_vpc_security_group_ingress_rule.planetscale : r.from_port]) == toset([5432, 6432])
    error_message = "PrivateLink admits the direct (5432) and pooler (6432) ports."
  }

  assert {
    condition     = jsondecode(module.eks.cluster_addons["vpc-cni"].configuration_values).enableNetworkPolicy == "true"
    error_message = "vpc-cni must enable network policy enforcement so the Helm chart's NetworkPolicies are enforced."
  }
}

run "production_shape_with_two_zones" {
  command = plan

  variables {
    environment        = "production"
    cloud_zone_name    = "cloud.intentapp.dev"
    accounts_zone_name = "accounts.intentapp.dev"
    cloud_domain       = "cloud.intentapp.dev"
    accounts_domain    = "accounts.intentapp.dev"
  }

  assert {
    condition     = length(aws_route53_zone.this) == 2
    error_message = "Production delegates the tenant and accounts zones separately."
  }

  assert {
    condition     = aws_route53_record.cloud_wildcard.name == "*.cloud.intentapp.dev"
    error_message = "The tenant wildcard sits under the cloud zone."
  }
}

run "longest_environment_name_fits_name_limits" {
  command = plan

  variables {
    environment        = "abcdefghijkl"
    cloud_zone_name    = "staging.intentapp.dev"
    accounts_zone_name = "staging.intentapp.dev"
    cloud_domain       = "cloud.staging.intentapp.dev"
    accounts_domain    = "accounts.staging.intentapp.dev"
  }
}

run "domain_outside_zone_is_rejected" {
  command = plan

  variables {
    environment        = "staging"
    cloud_zone_name    = "staging.intentapp.dev"
    accounts_zone_name = "staging.intentapp.dev"
    cloud_domain       = "cloud.example.com"
    accounts_domain    = "accounts.staging.intentapp.dev"
  }

  expect_failures = [terraform_data.dns_names_in_zones]
}

run "alb_idle_not_below_server_keepalive_is_rejected" {
  command = plan

  variables {
    environment                            = "staging"
    cloud_zone_name                        = "staging.intentapp.dev"
    accounts_zone_name                     = "staging.intentapp.dev"
    cloud_domain                           = "cloud.staging.intentapp.dev"
    accounts_domain                        = "accounts.staging.intentapp.dev"
    accounts_server_keepalive_idle_seconds = 10
  }

  expect_failures = [aws_lb.accounts]
}
