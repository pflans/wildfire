# Optional stop schedule to save cost. The deploy workflow starts the instance again.

resource "aws_iam_role" "scheduler" {
  count = var.stop_schedule_enabled ? 1 : 0
  name  = "${local.name}-scheduler"

  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect    = "Allow"
      Principal = { Service = "scheduler.amazonaws.com" }
      Action    = "sts:AssumeRole"
      Condition = {
        StringEquals = { "aws:SourceAccount" = data.aws_caller_identity.current.account_id }
      }
    }]
  })
}

resource "aws_iam_role_policy" "scheduler" {
  count = var.stop_schedule_enabled ? 1 : 0
  name  = "stop-instance"
  role  = aws_iam_role.scheduler[0].id

  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect   = "Allow"
      Action   = "ec2:StopInstances"
      Resource = aws_instance.app.arn
    }]
  })
}

resource "aws_scheduler_schedule" "stop" {
  count = var.stop_schedule_enabled ? 1 : 0
  name  = "${local.name}-stop"

  schedule_expression          = var.stop_schedule_expression
  schedule_expression_timezone = var.stop_schedule_timezone

  flexible_time_window {
    mode = "OFF"
  }

  target {
    arn      = "arn:aws:scheduler:::aws-sdk:ec2:stopInstances"
    role_arn = aws_iam_role.scheduler[0].arn
    input    = jsonencode({ InstanceIds = [aws_instance.app.id] })
  }
}
