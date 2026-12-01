data "archive_file" "bundle" {
  type        = "zip"
  source_dir  = var.lambda_bundle_dir
  output_path = "${path.module}/.build/lambda.zip"
  excludes    = ["**/__pycache__/**"]
}

resource "aws_lambda_function" "fn" {
  for_each         = local.functions
  function_name    = "cloudops-${replace(each.key, "_", "-")}"
  role             = each.value.role == "executor" ? aws_iam_role.executor.arn : aws_iam_role.agent.arn
  runtime          = "python3.12"
  handler          = "cloudops.handlers.${each.key}.handler"
  filename         = data.archive_file.bundle.output_path
  source_code_hash = data.archive_file.bundle.output_base64sha256
  timeout          = each.value.timeout
  memory_size      = 512
  environment {
    variables = merge(
      { CLOUDOPS_CONFIG = local.lambda_config },
      each.key == "intake" ? { STATE_MACHINE_ARN = local.state_machine_arn } : {},
    )
  }
  depends_on = [aws_iam_role_policy_attachment.basic]
}
