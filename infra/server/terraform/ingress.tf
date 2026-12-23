# Two public entry points, both owned by Terraform so DNS can alias them:
#
#   *.<cloud_domain>  -> NLB, TCP:443 passthrough -> router pods (target type ip).
#                        The router ends TLS itself (its own wildcard cert); nothing
#                        in front of it decrypts traffic.
#   <accounts_domain> -> ALB, HTTPS (ACM cert) + WAF -> intentd-accounts pods.
#
# The pods join the target groups through TargetGroupBinding resources in the
# server Helm chart; the AWS Load Balancer Controller only registers targets.

# --- Router NLB --------------------------------------------------------------

resource "aws_security_group" "router_nlb" {
  name_prefix = "${local.name}-router-nlb-"
  description = "Router NLB: TCP 443 from clients, to router pods"
  vpc_id      = module.vpc.vpc_id

  lifecycle {
    create_before_destroy = true
  }
}

resource "aws_vpc_security_group_ingress_rule" "router_nlb_clients" {
  for_each = toset(var.router_ingress_cidrs)

  security_group_id = aws_security_group.router_nlb.id
  description       = "TLS passthrough from clients"
  cidr_ipv4         = each.value
  ip_protocol       = "tcp"
  from_port         = 443
  to_port           = 443
}

resource "aws_vpc_security_group_egress_rule" "router_nlb_to_pods" {
  security_group_id            = aws_security_group.router_nlb.id
  description                  = "Traffic and health checks to router pods"
  referenced_security_group_id = module.eks.node_security_group_id
  ip_protocol                  = "tcp"
  from_port                    = var.router_port
  to_port                      = var.router_port
}

resource "aws_vpc_security_group_ingress_rule" "nodes_from_router_nlb" {
  security_group_id            = module.eks.node_security_group_id
  description                  = "Router NLB to router pods"
  referenced_security_group_id = aws_security_group.router_nlb.id
  ip_protocol                  = "tcp"
  from_port                    = var.router_port
  to_port                      = var.router_port
}

resource "aws_lb" "router" {
  name               = "${local.name}-router"
  load_balancer_type = "network"
  internal           = false
  subnets            = module.vpc.public_subnets
  security_groups    = [aws_security_group.router_nlb.id]

  enable_cross_zone_load_balancing = true
  enable_deletion_protection       = var.load_balancer_deletion_protection
}

resource "aws_lb_target_group" "router" {
  name        = "${local.name}-router"
  port        = var.router_port
  protocol    = "TCP"
  target_type = "ip"
  vpc_id      = module.vpc.vpc_id

  # The router sees the NLB's address, not the client's. Turning this on
  # would need client CIDRs on the node security group.
  preserve_client_ip = false

  # Router pods get SIGTERM, stop taking new upgrades and close their sockets
  # within the pod grace period. After this delay the NLB resets anything left.
  deregistration_delay   = 90
  connection_termination = true

  health_check {
    protocol            = "TCP"
    port                = "traffic-port"
    interval            = 10
    healthy_threshold   = 2
    unhealthy_threshold = 2
  }
}

resource "aws_lb_listener" "router_tls_passthrough" {
  load_balancer_arn = aws_lb.router.arn
  port              = 443
  protocol          = "TCP"

  # The NLB drops a flow idle for this long. Clients and the router heartbeat
  # every 30 s (intent-transport HEARTBEAT_INTERVAL), well inside it.
  tcp_idle_timeout_seconds = 350

  default_action {
    type             = "forward"
    target_group_arn = aws_lb_target_group.router.arn
  }
}

# --- Accounts ALB ------------------------------------------------------------

resource "aws_security_group" "accounts_alb" {
  name_prefix = "${local.name}-accounts-alb-"
  description = "Accounts ALB: HTTPS from the internet, to intentd-accounts pods"
  vpc_id      = module.vpc.vpc_id

  lifecycle {
    create_before_destroy = true
  }
}

resource "aws_vpc_security_group_ingress_rule" "accounts_alb_public" {
  for_each = { https = 443, http_redirect = 80 }

  security_group_id = aws_security_group.accounts_alb.id
  description       = "Public ${each.key}"
  cidr_ipv4         = "0.0.0.0/0"
  ip_protocol       = "tcp"
  from_port         = each.value
  to_port           = each.value
}

resource "aws_vpc_security_group_egress_rule" "accounts_alb_to_pods" {
  security_group_id            = aws_security_group.accounts_alb.id
  description                  = "Traffic and health checks to intentd-accounts pods"
  referenced_security_group_id = module.eks.node_security_group_id
  ip_protocol                  = "tcp"
  from_port                    = var.accounts_port
  to_port                      = var.accounts_port
}

resource "aws_vpc_security_group_ingress_rule" "nodes_from_accounts_alb" {
  security_group_id            = module.eks.node_security_group_id
  description                  = "Accounts ALB to intentd-accounts pods"
  referenced_security_group_id = aws_security_group.accounts_alb.id
  ip_protocol                  = "tcp"
  from_port                    = var.accounts_port
  to_port                      = var.accounts_port
}

resource "aws_lb" "accounts" {
  name               = "${local.name}-accounts"
  load_balancer_type = "application"
  internal           = false
  subnets            = module.vpc.public_subnets
  security_groups    = [aws_security_group.accounts_alb.id]

  idle_timeout               = var.accounts_alb_idle_timeout
  drop_invalid_header_fields = true
  desync_mitigation_mode     = "strictest"
  enable_deletion_protection = var.load_balancer_deletion_protection

  lifecycle {
    precondition {
      condition     = var.accounts_alb_idle_timeout < var.accounts_server_keepalive_idle_seconds
      error_message = "accounts_alb_idle_timeout must be lower than accounts_server_keepalive_idle_seconds, or the ALB can reuse a connection intentd-accounts just closed (502). Deploy an intentd-accounts version with a longer keep-alive idle and raise that variable (README.md, Timeouts)."
    }
  }
}

resource "aws_lb_target_group" "accounts" {
  name        = "${local.name}-accounts"
  port        = var.accounts_port
  protocol    = "HTTP"
  target_type = "ip"
  vpc_id      = module.vpc.vpc_id

  # intentd-accounts lets in-flight requests finish for up to 20 s on
  # shutdown (SHUTDOWN_GRACE).
  deregistration_delay = 25

  health_check {
    protocol            = "HTTP"
    path                = "/healthz"
    port                = "traffic-port"
    matcher             = "200"
    interval            = 10
    timeout             = 5
    healthy_threshold   = 2
    unhealthy_threshold = 3
  }
}

resource "aws_lb_listener" "accounts_https" {
  load_balancer_arn = aws_lb.accounts.arn
  port              = 443
  protocol          = "HTTPS"
  ssl_policy        = "ELBSecurityPolicy-TLS13-1-2-2021-06"
  certificate_arn   = aws_acm_certificate_validation.accounts.certificate_arn

  default_action {
    type             = "forward"
    target_group_arn = aws_lb_target_group.accounts.arn
  }
}

resource "aws_lb_listener" "accounts_http_redirect" {
  load_balancer_arn = aws_lb.accounts.arn
  port              = 80
  protocol          = "HTTP"

  default_action {
    type = "redirect"

    redirect {
      protocol    = "HTTPS"
      port        = "443"
      status_code = "HTTP_301"
    }
  }
}
