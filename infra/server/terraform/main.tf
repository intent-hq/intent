# One Intent server stack (router, servers, NATS, accounts) on EKS. See
# README.md for the runbook and the shape of the stack.

data "aws_partition" "current" {}

data "aws_availability_zones" "available" {
  state = "available"

  filter {
    name   = "opt-in-status"
    values = ["opt-in-not-required"]
  }
}

locals {
  name      = "intent-${var.environment}"
  partition = data.aws_partition.current.partition
  azs       = slice(data.aws_availability_zones.available.names, 0, var.az_count)

  # Secrets Manager path the External Secrets role may read.
  secret_prefix = "intent/${var.environment}"

  tags = merge(var.extra_tags, {
    Project     = "intent"
    Environment = var.environment
    ManagedBy   = "terraform"
    Source      = "intent-hq/intent/infra/server/terraform"
  })
}
