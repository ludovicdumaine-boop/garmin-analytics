output "version" {
  value       = "1.0.0"
  description = "Module version — bump major on breaking changes."
}

output "kms_key_arn" {
  description = "ARN of the data lake CMK."
  value       = aws_kms_key.data.arn
}

output "kms_key_id" {
  description = "ID of the data lake CMK."
  value       = aws_kms_key.data.key_id
}

output "lake_bucket_name" {
  description = "Name of the S3 data lake bucket."
  value       = aws_s3_bucket.lake.bucket
}

output "lake_bucket_arn" {
  description = "ARN of the S3 data lake bucket."
  value       = aws_s3_bucket.lake.arn
}

output "garmin_api_key_secret_arn" {
  description = "ARN of the existing GarminLD API key secret (read-only, managed outside Terraform)."
  value       = data.aws_secretsmanager_secret.garmin_api_key.arn
}

output "garmin_bearer_token_secret_arn" {
  description = "ARN of the bearer token cache secret."
  value       = aws_secretsmanager_secret.garmin_bearer_token.arn
}

output "sync_state_table_name" {
  description = "DynamoDB sync state table name."
  value       = aws_dynamodb_table.sync_state.name
}

output "sync_state_table_arn" {
  description = "DynamoDB sync state table ARN."
  value       = aws_dynamodb_table.sync_state.arn
}

output "settings_table_name" {
  description = "DynamoDB settings table name."
  value       = aws_dynamodb_table.settings.name
}

output "settings_table_arn" {
  description = "DynamoDB settings table ARN."
  value       = aws_dynamodb_table.settings.arn
}

output "pr_overrides_table_name" {
  description = "DynamoDB PR overrides table name."
  value       = aws_dynamodb_table.pr_overrides.name
}

output "pr_overrides_table_arn" {
  description = "DynamoDB PR overrides table ARN."
  value       = aws_dynamodb_table.pr_overrides.arn
}

output "sync_requests_table_name" {
  description = "DynamoDB sync requests table name."
  value       = aws_dynamodb_table.sync_requests.name
}

output "sync_requests_table_arn" {
  description = "DynamoDB sync requests table ARN."
  value       = aws_dynamodb_table.sync_requests.arn
}

output "artifacts_bucket_name" {
  description = "S3 bucket for Lambda packages too large for direct upload."
  # Taken from the versioning resource so uploads wait until versioning is on.
  value = aws_s3_bucket_versioning.artifacts.bucket
}

output "glue_database_name" {
  description = "Glue catalog database name."
  value       = aws_glue_catalog_database.lake.name
}
