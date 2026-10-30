output "instance_id" {
  value = aws_instance.app.id
}

output "public_ip" {
  description = "Elastic IP; point the environment's DNS A record here."
  value       = aws_eip.app.public_ip
}

output "deploy_role_arn" {
  description = "Role for the GitHub deploy workflow (aws-actions/configure-aws-credentials)."
  value       = aws_iam_role.deploy.arn
}

output "ecr_repository_url" {
  value = data.aws_ecr_repository.wildfire.repository_url
}

output "state_volume_id" {
  value = aws_ebs_volume.state.id
}

output "host_dir" {
  value = local.host_dir
}

output "parameter_path" {
  value = "${local.parameter_path}/"
}
