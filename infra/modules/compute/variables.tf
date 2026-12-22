variable "kms_key_arn" {
  description = "ARN of the data lake KMS CMK."
  type        = string
}

variable "lake_bucket_name" {
  description = "Name of the S3 data lake bucket."
  type        = string
}

variable "lake_bucket_arn" {
  description = "ARN of the S3 data lake bucket."
  type        = string
}

variable "garmin_api_key_secret_arn" {
  description = "ARN of the GarminLD personal API key secret."
  type        = string
}

variable "garmin_bearer_token_secret_arn" {
  description = "ARN of the bearer token cache secret."
  type        = string
}

variable "sync_state_table_name" {
  description = "DynamoDB sync state table name."
  type        = string
}

variable "sync_state_table_arn" {
  description = "DynamoDB sync state table ARN."
  type        = string
}

variable "sync_requests_table_name" {
  description = "DynamoDB sync requests table name."
  type        = string
}

variable "sync_requests_table_arn" {
  description = "DynamoDB sync requests table ARN."
  type        = string
}

variable "ingestion_zip_path" {
  description = "Absolute path to the ingestion Lambda zip package (dist/ingestion.zip)."
  type        = string
  default     = ""
}

variable "deploy_ingestion_lambda" {
  description = "Set to true once dist/ingestion.zip has been built."
  type        = bool
  default     = false
}

variable "settings_table_name" {
  description = "DynamoDB settings table name (written by the dashboard)."
  type        = string
}

variable "settings_table_arn" {
  description = "DynamoDB settings table ARN."
  type        = string
}

variable "pr_overrides_table_name" {
  description = "DynamoDB activity-corrections table name (written by the dashboard)."
  type        = string
}

variable "pr_overrides_table_arn" {
  description = "DynamoDB activity-corrections table ARN."
  type        = string
}

variable "glue_database_name" {
  description = "Glue catalog database holding the curated Iceberg tables."
  type        = string
}

variable "artifacts_bucket_name" {
  description = "S3 bucket holding Lambda packages over 50 MB."
  type        = string
}

variable "processing_zip_path" {
  description = "Absolute path to dist/processing.zip (forward slashes)."
  type        = string
  default     = ""
}

variable "deploy_processing_lambda" {
  description = "Set to true once dist/processing.zip has been built."
  type        = bool
  default     = false
}

variable "terrain_zip_path" {
  description = "Absolute path to dist/terrain.zip (forward slashes)."
  type        = string
  default     = ""
}

variable "deploy_terrain_lambda" {
  description = "Set to true once dist/terrain.zip has been built."
  type        = bool
  default     = false
}

variable "sync_schedule_expression" {
  description = "EventBridge Scheduler cron or rate expression for the daily sync."
  type        = string
  default     = "cron(0 3 * * ? *)" # 03:00 UTC daily.
}
