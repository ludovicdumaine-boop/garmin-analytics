# Module: dashboard_access
# The IAM role that the local Streamlit dashboard assumes from the owner's PC.
# Read-only on the prepared data. Write access only to the settings, PR-override
# and sync-request tables. It can send the two dashboard events and nothing else:
# no access to the raw zone, to secrets, or to any other service.

data "aws_region" "current" {}
data "aws_caller_identity" "current" {}

locals {
  region      = data.aws_region.current.name
  account_id  = data.aws_caller_identity.current.account_id
  glue_prefix = "arn:aws:glue:${local.region}:${local.account_id}"
}

resource "aws_iam_role" "dashboard" {
  name                 = "garmin-analytics-dashboard"
  description          = "Assumed from the owner's PC to run the local dashboard"
  max_session_duration = 43200 # 12 hours

  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect    = "Allow"
      Principal = { AWS = var.trusted_principal_arn }
      Action    = "sts:AssumeRole"
    }]
  })
}

resource "aws_iam_role_policy" "dashboard" {
  name = "garmin-analytics-dashboard-inline"
  role = aws_iam_role.dashboard.id

  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        # Iceberg data and metadata files, and the per-activity stream files.
        Sid      = "S3ReadPreparedData"
        Effect   = "Allow"
        Action   = ["s3:GetObject"]
        Resource = ["${var.lake_bucket_arn}/lake/*", "${var.lake_bucket_arn}/validated/activities/*"]
      },
      {
        # Listing is limited to the same prefixes, so the raw zone's key names stay hidden.
        Sid      = "S3ListPreparedData"
        Effect   = "Allow"
        Action   = ["s3:ListBucket"]
        Resource = var.lake_bucket_arn
        Condition = {
          StringLike = { "s3:prefix" = ["lake/*", "validated/activities/*"] }
        }
      },
      {
        Sid      = "KMSDecryptThroughS3"
        Effect   = "Allow"
        Action   = ["kms:Decrypt"]
        Resource = var.kms_key_arn
        Condition = {
          StringEquals = { "kms:ViaService" = "s3.${local.region}.amazonaws.com" }
        }
      },
      {
        Sid    = "GlueReadCatalog"
        Effect = "Allow"
        Action = ["glue:GetDatabase", "glue:GetTable", "glue:GetTables"]
        Resource = [
          "${local.glue_prefix}:catalog",
          "${local.glue_prefix}:database/${var.glue_database_name}",
          "${local.glue_prefix}:table/${var.glue_database_name}/*"
        ]
      },
      {
        Sid      = "DynamoDBReadSyncState"
        Effect   = "Allow"
        Action   = ["dynamodb:GetItem", "dynamodb:Query"]
        Resource = [var.sync_state_table_arn]
      },
      {
        Sid    = "DynamoDBSettingsOverridesRequests"
        Effect = "Allow"
        Action = [
          "dynamodb:GetItem",
          "dynamodb:Query",
          "dynamodb:PutItem",
          "dynamodb:UpdateItem",
          "dynamodb:DeleteItem"
        ]
        Resource = [var.settings_table_arn, var.pr_overrides_table_arn, var.sync_requests_table_arn]
      },
      {
        # Only the two events the platform reacts to, only from the dashboard.
        Sid      = "SendDashboardEvents"
        Effect   = "Allow"
        Action   = ["events:PutEvents"]
        Resource = "arn:aws:events:${local.region}:${local.account_id}:event-bus/default"
        Condition = {
          StringEquals = {
            "events:source"      = ["garmin-analytics.ui"]
            "events:detail-type" = ["SyncRequested", "RecomputeRequested"]
          }
        }
      }
    ]
  })
}
