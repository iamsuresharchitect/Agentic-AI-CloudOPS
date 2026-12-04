output "intake_url" {
  description = "Set as ServiceNow property x_cloudops.intake_url."
  value       = "${aws_api_gateway_stage.v1.invoke_url}/intake"
}

output "approval_url" {
  description = "Set as ServiceNow property x_cloudops.approval_url."
  value       = "${aws_api_gateway_stage.v1.invoke_url}/approval"
}

output "hmac_secret_name" {
  description = "Copy its value into ServiceNow property x_cloudops.hmac_secret."
  value       = aws_secretsmanager_secret.hmac.name
}

output "servicenow_secret_name" {
  description = "Put {\"client_id\": ..., \"client_secret\": ...} here after creating the ServiceNow OAuth client."
  value       = aws_secretsmanager_secret.servicenow.name
}

output "state_machine_arn" {
  value = aws_sfn_state_machine.workflow.arn
}

output "agent_role_name" {
  value = aws_iam_role.agent.name
}

output "executor_role_name" {
  value = aws_iam_role.executor.name
}

output "alerts_topic_arn" {
  value = aws_sns_topic.alerts.arn
}

output "dashboard_url" {
  value = "https://${var.region}.console.aws.amazon.com/cloudwatch/home?region=${var.region}#dashboards/dashboard/${aws_cloudwatch_dashboard.agent.dashboard_name}"
}
