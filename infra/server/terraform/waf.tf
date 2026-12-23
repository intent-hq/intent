# intentd-accounts leaves per-client rate and connection limits to the edge
# (crate intent-accounts, http.rs). An ALB alone does not rate-limit, so WAF does it per client IP:
# a broad limit on everything, and a tighter one on the OAuth start and
# callback routes, which each cost a provider round trip.
#
# Request sampling is off on the ACL and every rule: sign-in callback URLs
# carry one-time codes and state, and logging redaction does not apply to
# sampled requests. Metrics stay on.

resource "aws_wafv2_web_acl" "accounts" {
  name        = "${local.name}-accounts"
  description = "Rate limits and managed protections for the account API"
  scope       = "REGIONAL"

  default_action {
    allow {}
  }

  rule {
    name     = "auth-start-callback-per-ip"
    priority = 10

    action {
      block {}
    }

    statement {
      rate_based_statement {
        limit                 = var.waf_auth_rate_limit_per_ip
        evaluation_window_sec = 300
        aggregate_key_type    = "IP"

        scope_down_statement {
          regex_match_statement {
            regex_string = "^/v1/auth/[^/]+/(start|callback)$"

            field_to_match {
              uri_path {}
            }

            text_transformation {
              priority = 0
              type     = "NONE"
            }
          }
        }
      }
    }

    visibility_config {
      cloudwatch_metrics_enabled = true
      metric_name                = "${local.name}-accounts-auth-rate"
      sampled_requests_enabled   = false
    }
  }

  rule {
    name     = "all-per-ip"
    priority = 20

    action {
      block {}
    }

    statement {
      rate_based_statement {
        limit                 = var.waf_rate_limit_per_ip
        evaluation_window_sec = 300
        aggregate_key_type    = "IP"
      }
    }

    visibility_config {
      cloudwatch_metrics_enabled = true
      metric_name                = "${local.name}-accounts-rate"
      sampled_requests_enabled   = false
    }
  }

  rule {
    name     = "aws-ip-reputation"
    priority = 30

    override_action {
      none {}
    }

    statement {
      managed_rule_group_statement {
        vendor_name = "AWS"
        name        = "AWSManagedRulesAmazonIpReputationList"
      }
    }

    visibility_config {
      cloudwatch_metrics_enabled = true
      metric_name                = "${local.name}-accounts-ip-reputation"
      sampled_requests_enabled   = false
    }
  }

  rule {
    name     = "aws-known-bad-inputs"
    priority = 40

    override_action {
      none {}
    }

    statement {
      managed_rule_group_statement {
        vendor_name = "AWS"
        name        = "AWSManagedRulesKnownBadInputsRuleSet"
      }
    }

    visibility_config {
      cloudwatch_metrics_enabled = true
      metric_name                = "${local.name}-accounts-bad-inputs"
      sampled_requests_enabled   = false
    }
  }

  visibility_config {
    cloudwatch_metrics_enabled = true
    metric_name                = "${local.name}-accounts"
    sampled_requests_enabled   = false
  }
}

resource "aws_wafv2_web_acl_association" "accounts" {
  resource_arn = aws_lb.accounts.arn
  web_acl_arn  = aws_wafv2_web_acl.accounts.arn
}

# WAF requires the log group name to start with aws-waf-logs-.
resource "aws_cloudwatch_log_group" "accounts_waf" {
  name              = "aws-waf-logs-${local.name}-accounts"
  retention_in_days = 30
}

resource "aws_wafv2_web_acl_logging_configuration" "accounts" {
  resource_arn            = aws_wafv2_web_acl.accounts.arn
  log_destination_configs = [aws_cloudwatch_log_group.accounts_waf.arn]

  # Sign-in redirects carry one-time codes and state in the query string;
  # log blocked requests only, without the query string.
  redacted_fields {
    query_string {}
  }

  logging_filter {
    default_behavior = "DROP"

    filter {
      behavior    = "KEEP"
      requirement = "MEETS_ANY"

      condition {
        action_condition {
          action = "BLOCK"
        }
      }
    }
  }
}
