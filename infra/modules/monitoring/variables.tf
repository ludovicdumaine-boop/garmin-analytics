variable "alert_email" {
  description = "E-mail address that receives the alarms."
  type        = string
}

variable "sync_alert_after_days" {
  description = "Alert when no sync has completed for this many days."
  type        = number
  default     = 7

  validation {
    # CloudWatch evaluates an alarm over at most 7 days.
    condition     = var.sync_alert_after_days >= 1 && var.sync_alert_after_days <= 7 && floor(var.sync_alert_after_days) == var.sync_alert_after_days
    error_message = "sync_alert_after_days must be a whole number from 1 to 7."
  }
}

variable "compaction_stale_days" {
  description = "Alert when the last compaction is older than this many days."
  type        = number
  default     = 8
}

variable "lambda_function_names" {
  description = "Short name => Lambda function name, one error alarm each."
  type        = map(string)
}
