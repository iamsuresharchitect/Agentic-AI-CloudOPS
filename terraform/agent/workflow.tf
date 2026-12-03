resource "aws_sfn_state_machine" "workflow" {
  name     = local.state_machine_name
  role_arn = aws_iam_role.workflow.arn
  definition = templatefile("${path.module}/state_machine.asl.json.tftpl", {
    fn                            = { for k, f in aws_lambda_function.fn : k => f.arn }
    approval_ttl_seconds          = lookup(local.settings, "approval_ttl_minutes", 240) * 60
    clarification_timeout_seconds = lookup(local.settings, "clarification_timeout_minutes", 120) * 60
    closeout_modes                = local.closeout_modes
  })
}

# Any execution that dies (unhandled failure, timeout, manual abort) hands the ticket to TechOPS.
resource "aws_cloudwatch_event_rule" "workflow_ended" {
  name = "cloudops-workflow-ended"
  event_pattern = jsonencode({
    source        = ["aws.states"]
    "detail-type" = ["Step Functions Execution Status Change"]
    detail = {
      status          = ["FAILED", "TIMED_OUT", "ABORTED"]
      stateMachineArn = [aws_sfn_state_machine.workflow.arn]
    }
  })
}

resource "aws_cloudwatch_event_target" "workflow_ended" {
  rule = aws_cloudwatch_event_rule.workflow_ended.name
  arn  = aws_lambda_function.fn["execution_failed"].arn
  retry_policy {
    maximum_retry_attempts       = 4
    maximum_event_age_in_seconds = 3600
  }
}

resource "aws_lambda_permission" "events" {
  statement_id  = "AllowEventBridge"
  action        = "lambda:InvokeFunction"
  function_name = aws_lambda_function.fn["execution_failed"].function_name
  principal     = "events.amazonaws.com"
  source_arn    = aws_cloudwatch_event_rule.workflow_ended.arn
}
