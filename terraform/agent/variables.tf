variable "region" {
  description = "Region that hosts the agent stack."
  type        = string
}

variable "settings_file" {
  description = "Path to the agent settings JSON (see config/settings.example.json)."
  type        = string
}

variable "servicenow_egress_cidrs" {
  description = "ServiceNow instance outbound IP ranges; the API WAF blocks everything else."
  type        = list(string)
  validation {
    condition     = length(var.servicenow_egress_cidrs) > 0
    error_message = "At least one ServiceNow egress CIDR is required."
  }
}

variable "lambda_bundle_dir" {
  description = "Directory produced by infra/scripts/build_lambda.sh."
  type        = string
  default     = "../../build/lambda"
}

variable "alert_email" {
  description = "Email address for CloudOps agent alarms (confirm the subscription email AWS sends). Empty = no email."
  type        = string
  default     = ""
}

variable "log_retention_days" {
  description = "How long the agent's Lambda logs are kept."
  type        = number
  default     = 30
}
