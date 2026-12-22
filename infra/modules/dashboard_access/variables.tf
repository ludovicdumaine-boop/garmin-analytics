variable "trusted_principal_arn" {
  description = "ARN of the IAM identity allowed to assume the dashboard role (the owner's IAM user)."
  type        = string
}

variable "lake_bucket_arn" {
  description = "ARN of the data lake bucket."
  type        = string
}

variable "kms_key_arn" {
  description = "ARN of the data lake KMS key."
  type        = string
}

variable "glue_database_name" {
  description = "Glue database holding the curated Iceberg tables."
  type        = string
}

variable "sync_state_table_arn" {
  description = "ARN of the sync-state DynamoDB table (read only)."
  type        = string
}

variable "settings_table_arn" {
  description = "ARN of the settings DynamoDB table."
  type        = string
}

variable "pr_overrides_table_arn" {
  description = "ARN of the PR-overrides DynamoDB table."
  type        = string
}

variable "sync_requests_table_arn" {
  description = "ARN of the sync-requests DynamoDB table."
  type        = string
}
