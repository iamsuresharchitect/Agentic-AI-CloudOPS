data "aws_iam_policy_document" "lambda_trust" {
  statement {
    actions = ["sts:AssumeRole"]
    principals {
      type        = "Service"
      identifiers = ["lambda.amazonaws.com"]
    }
  }
}

resource "aws_iam_role" "agent" {
  name               = "CloudOpsAgentRole"
  assume_role_policy = data.aws_iam_policy_document.lambda_trust.json
}

resource "aws_iam_role" "executor" {
  name               = "CloudOpsExecutorRole"
  assume_role_policy = data.aws_iam_policy_document.lambda_trust.json
}

resource "aws_iam_role_policy_attachment" "basic" {
  for_each   = { agent = aws_iam_role.agent.name, executor = aws_iam_role.executor.name }
  role       = each.value
  policy_arn = "arn:aws:iam::aws:policy/service-role/AWSLambdaBasicExecutionRole"
}

resource "aws_iam_role_policy" "agent" {
  name = "cloudops-agent"
  role = aws_iam_role.agent.id
  policy = templatefile("${path.module}/policies/agent.json.tftpl", {
    table_arn          = aws_dynamodb_table.state.arn
    bucket_arn         = aws_s3_bucket.transcripts.arn
    secret_arns        = [aws_secretsmanager_secret.servicenow.arn, aws_secretsmanager_secret.hmac.arn]
    readonly_role_arns = local.readonly_role_arns
    bedrock_arns       = local.bedrock_arns
    state_machine_arn  = local.state_machine_arn
  })
}

resource "aws_iam_role_policy" "executor" {
  name = "cloudops-executor"
  role = aws_iam_role.executor.id
  policy = templatefile("${path.module}/policies/executor.json.tftpl", {
    table_arn          = aws_dynamodb_table.state.arn
    secret_arns        = [aws_secretsmanager_secret.servicenow.arn, aws_secretsmanager_secret.hmac.arn]
    kill_switch_arn    = aws_ssm_parameter.kill_switch.arn
    readonly_role_arns = local.readonly_role_arns
    fix_role_arns      = local.fix_role_arns
  })
}

data "aws_iam_policy_document" "sfn_trust" {
  statement {
    actions = ["sts:AssumeRole"]
    principals {
      type        = "Service"
      identifiers = ["states.amazonaws.com"]
    }
  }
}

resource "aws_iam_role" "workflow" {
  name               = "CloudOpsWorkflowRole"
  assume_role_policy = data.aws_iam_policy_document.sfn_trust.json
}

resource "aws_iam_role_policy" "workflow" {
  name = "invoke-cloudops-lambdas"
  role = aws_iam_role.workflow.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect   = "Allow"
      Action   = "lambda:InvokeFunction"
      Resource = [for f in aws_lambda_function.fn : f.arn]
    }]
  })
}
