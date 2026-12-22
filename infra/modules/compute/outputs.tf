output "version" {
  value       = "1.0.0"
  description = "Module version — bump major on breaking changes."
}

output "ingestion_lambda_arn" {
  description = "ARN of the ingestion Lambda function (empty string if not yet deployed)."
  value       = var.deploy_ingestion_lambda ? aws_lambda_function.ingestion[0].arn : ""
}

output "ingestion_lambda_name" {
  description = "Name of the ingestion Lambda function (empty string if not yet deployed)."
  value       = var.deploy_ingestion_lambda ? aws_lambda_function.ingestion[0].function_name : ""
}

output "manifest_arrived_rule_arn" {
  description = "ARN of the EventBridge rule that fires when a sync manifest arrives (target wired in P2)."
  value       = aws_cloudwatch_event_rule.manifest_arrived.arn
}
