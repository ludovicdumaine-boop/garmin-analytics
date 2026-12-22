output "lake_bucket_name" {
  description = "S3 data lake bucket name."
  value       = module.data.lake_bucket_name
}

output "glue_database_name" {
  description = "Glue catalog database name."
  value       = module.data.glue_database_name
}

output "ingestion_lambda_name" {
  description = "Ingestion Lambda function name."
  value       = module.compute.ingestion_lambda_name
}

output "alerts_topic_arn" {
  description = "SNS topic that receives the alarms (e-mail subscription)."
  value       = module.monitoring.alerts_topic_arn
}

output "garmin_api_key_secret_arn" {
  description = "ARN of the GarminLD personal API key secret (read-only, managed outside Terraform)."
  value       = module.data.garmin_api_key_secret_arn
}

output "dashboard_role_arn" {
  description = "ARN of the local dashboard's IAM role (role_arn in the garmin-dashboard profile)."
  value       = module.dashboard_access.role_arn
}

output "garmin_bearer_token_secret_arn" {
  description = "ARN of the bearer token cache secret."
  value       = module.data.garmin_bearer_token_secret_arn
}
