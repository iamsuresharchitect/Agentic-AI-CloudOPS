output "readonly_role_arn" {
  value = try(aws_iam_role.readonly[0].arn, null)
}

output "fix_role_arn" {
  value = try(aws_iam_role.fix[0].arn, null)
}

output "ssm_documents" {
  value = concat([for d in aws_ssm_document.plain : d.name], [aws_ssm_document.restart_service.name])
}
