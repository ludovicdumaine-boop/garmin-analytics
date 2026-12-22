# Module: monitoring (P5)
# One SNS topic with an e-mail subscription, and the alarms that publish to it.
# Each alarm sends one e-mail when it goes into alarm and one when it recovers.
#
# Metrics:
# - AWS/Lambda Errors per function (a failed run, including Lambda's two retries).
# - GarminAnalytics SyncCompleted (Service=ingestion): written by every completed sync.
# - GarminAnalytics DaysSinceCompaction (Service=compaction): written by every completed sync.
# The two custom metrics are log lines in CloudWatch's embedded metric format
# (src/common/garmin_analytics_common/metrics.py), so no extra permission is needed.

resource "aws_sns_topic" "alerts" {
  name = "garmin-analytics-alerts"
  # Not encrypted with the data key: alarm messages hold no personal data, and
  # CloudWatch would need a key-policy grant to publish to an encrypted topic.
}

resource "aws_sns_topic_subscription" "email" {
  topic_arn = aws_sns_topic.alerts.arn
  protocol  = "email"
  endpoint  = var.alert_email
}

locals {
  actions = [aws_sns_topic.alerts.arn]
  # Six-hour periods keep the evaluation within CloudWatch's 7-day limit.
  sync_period_s = 21600
}

resource "aws_cloudwatch_metric_alarm" "lambda_errors" {
  for_each = var.lambda_function_names

  alarm_name          = "garmin-analytics-${each.key}-failed"
  alarm_description   = "The ${each.key} Lambda reported an error. Check /aws/lambda/${each.value} in CloudWatch Logs."
  namespace           = "AWS/Lambda"
  metric_name         = "Errors"
  dimensions          = { FunctionName = each.value }
  statistic           = "Sum"
  period              = 3600
  evaluation_periods  = 1
  threshold           = 1
  comparison_operator = "GreaterThanOrEqualToThreshold"
  treat_missing_data  = "notBreaching"
  alarm_actions       = local.actions
  ok_actions          = local.actions
}

resource "aws_cloudwatch_metric_alarm" "no_sync" {
  alarm_name          = "garmin-analytics-no-sync"
  alarm_description   = "No Garmin sync has completed for ${var.sync_alert_after_days} days. Check the Sync page and /aws/lambda/garmin-analytics-ingestion."
  namespace           = "GarminAnalytics"
  metric_name         = "SyncCompleted"
  dimensions          = { Service = "ingestion" }
  statistic           = "Sum"
  period              = local.sync_period_s
  evaluation_periods  = var.sync_alert_after_days * 4
  datapoints_to_alarm = var.sync_alert_after_days * 4
  threshold           = 1
  comparison_operator = "LessThanThreshold"
  # No completed sync in a period counts as a bad period.
  treat_missing_data = "breaching"
  alarm_actions      = local.actions
  ok_actions         = local.actions
}

resource "aws_cloudwatch_metric_alarm" "compaction_stale" {
  alarm_name          = "garmin-analytics-compaction-stale"
  alarm_description   = "The weekly compaction has not completed for more than ${var.compaction_stale_days} days. Check /aws/lambda/garmin-analytics-compaction."
  namespace           = "GarminAnalytics"
  metric_name         = "DaysSinceCompaction"
  dimensions          = { Service = "compaction" }
  statistic           = "Maximum"
  period              = 86400
  evaluation_periods  = 1
  threshold           = var.compaction_stale_days
  comparison_operator = "GreaterThanThreshold"
  # Reported by the daily sync; if the sync stops, the no-sync alarm covers it.
  treat_missing_data = "notBreaching"
  alarm_actions      = local.actions
  ok_actions         = local.actions
}
