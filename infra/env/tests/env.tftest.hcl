# Plan-only checks with a mocked AWS provider; no credentials needed.
#   terraform init -backend=false && terraform test

mock_provider "aws" {
  mock_data "aws_caller_identity" {
    defaults = { account_id = "123456789012" }
  }

  mock_data "aws_iam_openid_connect_provider" {
    defaults = { arn = "arn:aws:iam::123456789012:oidc-provider/token.actions.githubusercontent.com" }
  }

  mock_data "aws_ecr_repository" {
    defaults = { arn = "arn:aws:ecr:us-east-2:123456789012:repository/wildfire" }
  }

  mock_data "aws_ssm_parameter" {
    defaults = { value = "ami-0123456789abcdef0" }
  }

  mock_resource "aws_instance" {
    defaults = {
      id  = "i-0123456789abcdef0"
      arn = "arn:aws:ec2:us-east-2:123456789012:instance/i-0123456789abcdef0"
    }
  }

  mock_resource "aws_iam_role" {
    defaults = { arn = "arn:aws:iam::123456789012:role/mock" }
  }

  mock_resource "aws_ebs_volume" {
    defaults = { id = "vol-0123456789abcdef0" }
  }
}

variables {
  environment           = "test"
  github_environment    = "test"
  site_domain           = "test.wildfire.patfm.com"
  stop_schedule_enabled = true
}

run "test_environment" {
  command = apply

  assert {
    condition     = aws_instance.app.instance_type == "t3.medium" && aws_ebs_volume.state.size == 30 && aws_ebs_volume.state.type == "gp3"
    error_message = "Expected a t3.medium with a 30 GB gp3 state volume."
  }

  assert {
    condition     = strcontains(aws_instance.app.user_data, "nvme-Amazon_Elastic_Block_Store_vol0123456789abcdef0") && strcontains(aws_instance.app.user_data, "/opt/wildfire-test/state")
    error_message = "User data must mount the state volume at /opt/wildfire-test/state."
  }

  assert {
    condition     = toset([for r in aws_vpc_security_group_ingress_rule.web : r.from_port]) == toset([80, 443])
    error_message = "Only ports 80 and 443 may be open."
  }

  assert {
    condition     = jsondecode(aws_iam_role.deploy.assume_role_policy).Statement[0].Condition.StringEquals["token.actions.githubusercontent.com:sub"] == "repo:pflans@923620/wildfire@1399256194:environment:test"
    error_message = "Deploy role must trust only the test GitHub environment."
  }

  assert {
    condition = [
      for s in jsondecode(aws_iam_role_policy.deploy.policy).Statement : s.Resource if s.Action == "ssm:SendCommand"
      ][0] == [
      "arn:aws:ec2:us-east-2:123456789012:instance/i-0123456789abcdef0",
      "arn:aws:ssm:us-east-2::document/AWS-RunShellScript",
    ]
    error_message = "Deploy role may send commands to this environment's instance only."
  }

  assert {
    condition     = contains(keys(aws_ssm_parameter.app), "FLASK_SECRET_KEY") && aws_ssm_parameter.app["FLASK_SECRET_KEY"].name == "/wildfire/test/FLASK_SECRET_KEY"
    error_message = "Parameters must live under /wildfire/test/."
  }

  assert {
    condition     = aws_ssm_parameter.site_domain.name == "/wildfire/test/caddy/SITE_DOMAIN" && aws_ssm_parameter.site_domain.value == "test.wildfire.patfm.com"
    error_message = "The Caddy site domain must be a parameter under /wildfire/test/caddy/, out of the app's .env."
  }

  assert {
    condition     = length(aws_scheduler_schedule.stop) == 1
    error_message = "test.tfvars turns the stop schedule on."
  }
}

run "no_stop_schedule" {
  command = plan

  variables {
    environment           = "prod"
    github_environment    = "production"
    stop_schedule_enabled = false
  }

  assert {
    condition     = length(aws_scheduler_schedule.stop) == 0 && length(aws_iam_role.scheduler) == 0
    error_message = "No stop schedule when it is off."
  }

  assert {
    condition     = jsondecode(aws_iam_role.deploy.assume_role_policy).Statement[0].Condition.StringEquals["token.actions.githubusercontent.com:sub"] == "repo:pflans@923620/wildfire@1399256194:environment:production"
    error_message = "Prod deploy role must trust only the production GitHub environment."
  }
}

run "rejects_unknown_environment" {
  command = plan

  variables {
    environment = "staging"
  }

  expect_failures = [var.environment]
}
