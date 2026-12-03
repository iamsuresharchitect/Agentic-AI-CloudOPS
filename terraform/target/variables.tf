variable "region" {
  description = "Region for the SSM documents in this run (IAM roles are global)."
  type        = string
}

variable "agent_account_id" {
  description = "Account that hosts the agent stack (roles are trusted from there)."
  type        = string
  validation {
    condition     = can(regex("^[0-9]{12}$", var.agent_account_id))
    error_message = "agent_account_id must be a 12-digit AWS account id."
  }
}

variable "create_roles" {
  description = "Create the IAM roles. True in exactly one run per account (roles are global)."
  type        = bool
  default     = true
}

variable "agent_role_name" {
  type    = string
  default = "CloudOpsAgentRole"
}

variable "executor_role_name" {
  type    = string
  default = "CloudOpsExecutorRole"
}

variable "allowed_services" {
  description = "Services the agent may restart (must match Settings.allowed_services)."
  type        = list(string)
  default     = ["nginx", "httpd", "W3SVC"]
}
