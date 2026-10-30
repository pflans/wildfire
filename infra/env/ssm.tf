# Parameter names only. Terraform writes a placeholder once and never touches the value
# again; set the real values by hand (see ../README.md).
resource "aws_ssm_parameter" "app" {
  for_each = toset(var.app_secret_names)

  name  = "${local.parameter_path}/${each.value}"
  type  = "SecureString"
  value = "unset"

  lifecycle {
    ignore_changes = [value]
  }
}

# Caddy settings live one level down, so the deploy does not copy them into the app's
# .env. Users are /wildfire/<env>/caddy/users/<name> SecureStrings holding bcrypt hashes,
# added by hand (docs/aws.md); Terraform does not manage them.
resource "aws_ssm_parameter" "site_domain" {
  name  = "${local.parameter_path}/caddy/SITE_DOMAIN"
  type  = "String"
  value = var.site_domain
}
