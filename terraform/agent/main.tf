data "aws_caller_identity" "current" {}

locals {
  account_id      = data.aws_caller_identity.current.account_id
  settings        = jsondecode(file(var.settings_file))
  target_accounts = distinct(values(local.settings.accounts))
  model_id        = lookup(local.settings, "model_id", "us.amazon.nova-2-lite-v1:0")
  bedrock_region  = lookup(local.settings, "bedrock_region", var.region)
  model_prefixed  = contains(["us", "eu", "apac", "global"], split(".", local.model_id)[0])
  foundation_id   = local.model_prefixed ? join(".", slice(split(".", local.model_id), 1, length(split(".", local.model_id)))) : local.model_id

  state_machine_name = "cloudops-incident"
  # Built from the name (not a reference) so Lambda config never depends on the state machine.
  state_machine_arn = "arn:aws:states:${var.region}:${local.account_id}:stateMachine:${local.state_machine_name}"
  kill_switch_name  = "/cloudops/execution_enabled"

  readonly_role_arns = [for a in local.target_accounts : "arn:aws:iam::${a}:role/CloudOpsAgentReadOnly"]
  fix_role_arns      = [for a in local.target_accounts : "arn:aws:iam::${a}:role/CloudOpsAgentFix"]
  bedrock_arns = [
    "arn:aws:bedrock:${local.bedrock_region}:${local.account_id}:inference-profile/${local.model_id}",
    "arn:aws:bedrock:*::foundation-model/${local.foundation_id}",
  ]

  # Lambda functions: only "execute" runs as the executor role.
  functions = {
    intake            = { role = "agent", timeout = 60 }
    approval_callback = { role = "agent", timeout = 60 }
    investigate       = { role = "agent", timeout = 900 }
    ask_caller        = { role = "agent", timeout = 60 }
    request_approval  = { role = "agent", timeout = 60 }
    mark_expired      = { role = "agent", timeout = 60 }
    closeout          = { role = "agent", timeout = 60 }
    execution_failed  = { role = "agent", timeout = 60 }
    execute           = { role = "executor", timeout = 900 }
  }
  closeout_modes = ["resolve", "handover", "rejected", "expired_final", "verify_failed", "blocked", "exec_failed", "no_answer", "yielded", "error"]

  lambda_config = jsonencode(merge(local.settings, {
    state_table       = aws_dynamodb_table.state.name
    transcript_bucket = aws_s3_bucket.transcripts.bucket
    snow_secret_arn   = aws_secretsmanager_secret.servicenow.arn
    hmac_secret_arn   = aws_secretsmanager_secret.hmac.arn
  }))
}

# ---------- state, transcripts, secrets, kill switch ----------

resource "aws_dynamodb_table" "state" {
  name         = "cloudops-incidents"
  billing_mode = "PAY_PER_REQUEST"
  hash_key     = "pk"
  attribute {
    name = "pk"
    type = "S"
  }
  ttl {
    attribute_name = "expires_at"
    enabled        = true
  }
  point_in_time_recovery {
    enabled = true
  }
  lifecycle {
    prevent_destroy = true
  }
}

resource "aws_s3_bucket" "transcripts" {
  bucket = "cloudops-transcripts-${local.account_id}-${var.region}"
  lifecycle {
    prevent_destroy = true
  }
}

resource "aws_s3_bucket_public_access_block" "transcripts" {
  bucket                  = aws_s3_bucket.transcripts.id
  block_public_acls       = true
  block_public_policy     = true
  ignore_public_acls      = true
  restrict_public_buckets = true
}

resource "aws_s3_bucket_server_side_encryption_configuration" "transcripts" {
  bucket = aws_s3_bucket.transcripts.id
  rule {
    apply_server_side_encryption_by_default {
      sse_algorithm = "AES256"
    }
  }
}

resource "aws_s3_bucket_lifecycle_configuration" "transcripts" {
  bucket = aws_s3_bucket.transcripts.id
  rule {
    id     = "expire-90-days"
    status = "Enabled"
    filter {}
    expiration {
      days = 90
    }
  }
}

resource "aws_s3_bucket_policy" "transcripts_tls" {
  bucket = aws_s3_bucket.transcripts.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Sid       = "DenyInsecureTransport"
      Effect    = "Deny"
      Principal = "*"
      Action    = "s3:*"
      Resource  = [aws_s3_bucket.transcripts.arn, "${aws_s3_bucket.transcripts.arn}/*"]
      Condition = { Bool = { "aws:SecureTransport" = "false" } }
    }]
  })
}

resource "aws_secretsmanager_secret" "servicenow" {
  name        = "cloudops/servicenow"
  description = "JSON {client_id, client_secret} for the ServiceNow OAuth client (set manually)."
}

resource "aws_secretsmanager_secret" "hmac" {
  name        = "cloudops/hmac"
  description = "Shared HMAC key for ServiceNow <-> agent API signatures."
}

resource "random_password" "hmac" {
  length  = 48
  special = false
}

resource "aws_secretsmanager_secret_version" "hmac" {
  secret_id     = aws_secretsmanager_secret.hmac.id
  secret_string = random_password.hmac.result
}

resource "aws_ssm_parameter" "kill_switch" {
  name        = local.kill_switch_name
  type        = "String"
  value       = "false"
  description = "'true' allows TechOPS-approved fixes to execute."
  lifecycle {
    ignore_changes = [value] # toggled by operators; terraform must not flip it back
  }
}
