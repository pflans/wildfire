# Account-wide resources, created once and used by every environment.
# State key: shared/terraform.tfstate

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
  region = "us-east-2"

  default_tags {
    tags = {
      Project   = "wildfire"
      ManagedBy = "terraform"
    }
  }
}

# GitHub Actions OIDC. Each environment's deploy role trusts this provider for its own
# GitHub environment only. AWS validates GitHub's certificate itself, so no thumbprint.
resource "aws_iam_openid_connect_provider" "github" {
  url            = "https://token.actions.githubusercontent.com"
  client_id_list = ["sts.amazonaws.com"]
}

# One repository for all environments, so an image tested on test is deployed to prod
# by its git SHA tag without a rebuild.
resource "aws_ecr_repository" "wildfire" {
  name                 = "wildfire"
  image_tag_mutability = "IMMUTABLE"

  image_scanning_configuration {
    scan_on_push = true
  }
}

resource "aws_ecr_lifecycle_policy" "wildfire" {
  repository = aws_ecr_repository.wildfire.name

  policy = jsonencode({
    rules = [{
      rulePriority = 1
      description  = "Keep the 10 newest images"
      selection = {
        tagStatus   = "any"
        countType   = "imageCountMoreThan"
        countNumber = 10
      }
      action = { type = "expire" }
    }]
  })
}

output "ecr_repository_url" {
  value = aws_ecr_repository.wildfire.repository_url
}

output "github_oidc_provider_arn" {
  value = aws_iam_openid_connect_provider.github.arn
}
