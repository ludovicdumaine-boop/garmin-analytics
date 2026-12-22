variable "aws_region" {
  description = "AWS region."
  type        = string
  default     = "eu-central-1"
}

variable "lake_bucket_name" {
  description = "Globally unique S3 bucket name for the data lake (e.g. garmin-analytics-lake-<account-id>)."
  type        = string
}

variable "sync_schedule_expression" {
  description = "EventBridge Scheduler expression for the daily sync."
  type        = string
  default     = "cron(0 3 * * ? *)"
}

variable "dashboard_trusted_principal_arn" {
  description = "IAM identity (the owner's user) allowed to assume the dashboard role."
  type        = string
}

variable "processing_zip_path" {
  description = "Absolute path to dist/processing.zip. Required when deploy_processing_lambda=true."
  type        = string
  default     = ""
}

variable "deploy_processing_lambda" {
  description = "Set to true once dist/processing.zip has been built."
  type        = bool
  default     = false
}

variable "terrain_zip_path" {
  description = "Absolute path to dist/terrain.zip. Required when deploy_terrain_lambda=true."
  type        = string
  default     = ""
}

variable "deploy_terrain_lambda" {
  description = "Set to true once dist/terrain.zip has been built."
  type        = bool
  default     = false
}

variable "ingestion_zip_path" {
  description = "Absolute path to dist/ingestion.zip. Required when deploy_ingestion_lambda=true."
  type        = string
  default     = ""
}

variable "deploy_ingestion_lambda" {
  description = "Set to true after pushing the ingestion container image to ECR."
  type        = bool
  default     = false
}

variable "alert_email" {
  description = "E-mail address that receives the alarms (confirm the subscription e-mail once)."
  type        = string
}

variable "sync_alert_after_days" {
  description = "Alert when no sync has completed for this many days (1 to 7)."
  type        = number
  default     = 7
}

variable "compaction_stale_days" {
  description = "Alert when the last compaction is older than this many days."
  type        = number
  default     = 8
}
