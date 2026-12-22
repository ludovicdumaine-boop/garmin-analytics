output "role_arn" {
  description = "ARN of the dashboard role. Put it in the garmin-dashboard profile of ~/.aws/config."
  value       = aws_iam_role.dashboard.arn
}
