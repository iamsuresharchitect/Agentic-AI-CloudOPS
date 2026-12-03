# CloudOps agent target-account resources.
# Run once per account with create_roles = true (IAM is global), then once per extra region with
# create_roles = false so the SSM documents exist in every region the agent investigates.
# Workspaces keep each region's state separate: terraform workspace select -or-create <region>

data "aws_caller_identity" "current" {}

locals {
  account_id = data.aws_caller_identity.current.account_id
  tpl = {
    agent_account_id   = var.agent_account_id
    agent_role_name    = var.agent_role_name
    executor_role_name = var.executor_role_name
    account_id         = local.account_id
  }
  plain_documents = toset([
    "CloudOps-Diag-TopProcesses", "CloudOps-Diag-DiskUsage", "CloudOps-Diag-ServiceStatus",
    "CloudOps-Diag-RecentSystemLogs", "CloudOps-Diag-Connectivity",
    "CloudOps-Fix-CleanupDisk", "CloudOps-Fix-ExtendFilesystem",
  ])
}

# ---------- IAM (global) ----------

resource "aws_iam_role" "readonly" {
  count                = var.create_roles ? 1 : 0
  name                 = "CloudOpsAgentReadOnly"
  max_session_duration = 3600
  assume_role_policy   = templatefile("${path.module}/policies/readonly-trust.json.tftpl", local.tpl)
}

resource "aws_iam_role_policy_attachment" "readonly_managed" {
  count      = var.create_roles ? 1 : 0
  role       = aws_iam_role.readonly[0].name
  policy_arn = "arn:aws:iam::aws:policy/ReadOnlyAccess"
}

resource "aws_iam_role_policy" "readonly_guardrails" {
  count  = var.create_roles ? 1 : 0
  name   = "cloudops-read-guardrails"
  role   = aws_iam_role.readonly[0].id
  policy = templatefile("${path.module}/policies/readonly-guardrails.json.tftpl", local.tpl)
}

resource "aws_iam_role" "fix" {
  count                = var.create_roles ? 1 : 0
  name                 = "CloudOpsAgentFix"
  max_session_duration = 3600
  assume_role_policy   = templatefile("${path.module}/policies/fix-trust.json.tftpl", local.tpl)
}

resource "aws_iam_role_policy" "fix_catalogue" {
  count  = var.create_roles ? 1 : 0
  name   = "cloudops-fix-catalogue"
  role   = aws_iam_role.fix[0].id
  policy = templatefile("${path.module}/policies/fix-catalogue.json.tftpl", local.tpl)
}

# ---------- SSM documents (regional) ----------

resource "aws_ssm_document" "plain" {
  for_each        = local.plain_documents
  name            = each.key
  document_type   = "Command"
  document_format = "YAML"
  content         = file("${path.module}/documents/${each.key}.yaml")
}

resource "aws_ssm_document" "restart_service" {
  name            = "CloudOps-Fix-RestartService"
  document_type   = "Command"
  document_format = "YAML"
  content = templatefile("${path.module}/documents/CloudOps-Fix-RestartService.yaml.tftpl", {
    allowed_services = jsonencode(var.allowed_services)
  })
}
