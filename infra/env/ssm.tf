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
