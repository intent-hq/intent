terraform {
  required_version = ">= 1.10.0, < 2.0.0"

  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = "~> 6.75"
    }
    helm = {
      source  = "hashicorp/helm"
      version = "~> 3.3"
    }
  }

  # Partial S3 backend: the bucket, key and region come from
  # `-backend-config=<env>.s3.tfbackend` (see README.md). State locking uses
  # the S3 lockfile, so no DynamoDB table is needed.
  backend "s3" {}
}
