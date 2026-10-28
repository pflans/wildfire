# One environment (test, prod). Apply with that environment's tfvars and state key:
#   terraform init -backend-config=../backend.hcl -backend-config=key=env/test/terraform.tfstate
#   terraform apply -var-file=test.tfvars
# The shared root (../shared) must be applied first.

terraform {
  required_version = ">= 1.10"

  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = "~> 6.0"
    }
  }

  backend "s3" {}
}

provider "aws" {
  region = var.region

  default_tags {
    tags = {
      Project     = "wildfire"
      Environment = var.environment
      ManagedBy   = "terraform"
    }
  }
}

locals {
  name           = "wildfire-${var.environment}"
  host_dir       = "/opt/wildfire-${var.environment}"
  parameter_path = "/wildfire/${var.environment}"
}

data "aws_caller_identity" "current" {}

# Created by the shared root.
data "aws_ecr_repository" "wildfire" {
  name = "wildfire"
}

data "aws_iam_openid_connect_provider" "github" {
  url = "https://token.actions.githubusercontent.com"
}
