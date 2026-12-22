# Processing (P2): the processing Lambda and the weekly compaction Lambda.
# Both use the same zip package (scripts/build_processing.cmd), gated on
# var.deploy_processing_lambda like the ingestion Lambda.

locals {
  processing_name = "garmin-analytics-processing"
  compaction_name = "garmin-analytics-compaction"
  processing_arn  = "arn:aws:lambda:${data.aws_region.current.name}:${data.aws_caller_identity.current.account_id}:function:${local.processing_name}"
  glue_prefix     = "arn:aws:glue:${data.aws_region.current.name}:${data.aws_caller_identity.current.account_id}"

  processing_env = {
    LAKE_BUCKET      = var.lake_bucket_name
    SYNC_STATE_TABLE = var.sync_state_table_name
    GLUE_DATABASE    = var.glue_database_name
    AWS_REGION_NAME  = data.aws_region.current.name
    LOG_LEVEL        = "INFO"
    TRIMP_SEX        = "male"
    SETTINGS_TABLE   = var.settings_table_name
    OVERRIDES_TABLE  = var.pr_overrides_table_name
  }
}

# ── IAM (shared by processing and compaction) ────────────────────────────────

resource "aws_iam_role" "processing_lambda" {
  name = "garmin-analytics-processing-lambda"
  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect    = "Allow"
      Principal = { Service = "lambda.amazonaws.com" }
      Action    = "sts:AssumeRole"
    }]
  })
}

resource "aws_iam_role_policy_attachment" "processing_basic_exec" {
  role       = aws_iam_role.processing_lambda.name
  policy_arn = "arn:aws:iam::aws:policy/service-role/AWSLambdaBasicExecutionRole"
}

resource "aws_iam_role_policy" "processing_lambda_inline" {
  name = "garmin-analytics-processing-inline"
  role = aws_iam_role.processing_lambda.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Sid      = "S3Read"
        Effect   = "Allow"
        Action   = ["s3:GetObject"]
        Resource = ["${var.lake_bucket_arn}/raw/*", "${var.lake_bucket_arn}/validated/*", "${var.lake_bucket_arn}/lake/*"]
      },
      {
        Sid      = "S3Write"
        Effect   = "Allow"
        Action   = ["s3:PutObject", "s3:DeleteObject"]
        Resource = ["${var.lake_bucket_arn}/validated/*", "${var.lake_bucket_arn}/lake/*"]
      },
      {
        Sid      = "S3List"
        Effect   = "Allow"
        Action   = ["s3:ListBucket"]
        Resource = var.lake_bucket_arn
      },
      {
        Sid      = "KMSDataKey"
        Effect   = "Allow"
        Action   = ["kms:GenerateDataKey", "kms:Decrypt"]
        Resource = var.kms_key_arn
      },
      {
        Sid    = "GlueCatalog"
        Effect = "Allow"
        Action = [
          "glue:GetDatabase",
          "glue:GetTable",
          "glue:GetTables",
          "glue:CreateTable",
          "glue:UpdateTable"
        ]
        Resource = [
          "${local.glue_prefix}:catalog",
          "${local.glue_prefix}:database/${var.glue_database_name}",
          "${local.glue_prefix}:table/${var.glue_database_name}/*"
        ]
      },
      {
        Sid      = "DynamoDBState"
        Effect   = "Allow"
        Action   = ["dynamodb:GetItem", "dynamodb:PutItem", "dynamodb:UpdateItem", "dynamodb:DeleteItem"]
        Resource = var.sync_state_table_arn
      },
      {
        # Read-only: the dashboard writes settings and corrections, processing applies them.
        Sid      = "DynamoDBReadSettings"
        Effect   = "Allow"
        Action   = ["dynamodb:GetItem", "dynamodb:Query"]
        Resource = [var.settings_table_arn, var.pr_overrides_table_arn]
      },
      {
        # Self-invocation to continue a backlog in the next run.
        Sid      = "InvokeSelf"
        Effect   = "Allow"
        Action   = "lambda:InvokeFunction"
        Resource = local.processing_arn
      }
    ]
  })
}

# ── Package upload ───────────────────────────────────────────────────────────
# The zip is over Lambda's 50 MB direct-upload limit, so Lambda reads it from S3.

resource "aws_s3_object" "processing_package" {
  count       = var.deploy_processing_lambda ? 1 : 0
  bucket      = var.artifacts_bucket_name
  key         = "lambda/processing.zip"
  source      = var.processing_zip_path
  source_hash = filemd5(var.processing_zip_path)
}

# ── Processing Lambda ────────────────────────────────────────────────────────

resource "aws_lambda_function" "processing" {
  count             = var.deploy_processing_lambda ? 1 : 0
  function_name     = local.processing_name
  role              = aws_iam_role.processing_lambda.arn
  package_type      = "Zip"
  s3_bucket         = aws_s3_object.processing_package[0].bucket
  s3_key            = aws_s3_object.processing_package[0].key
  s3_object_version = aws_s3_object.processing_package[0].version_id
  source_code_hash  = filebase64sha256(var.processing_zip_path)
  handler          = "garmin_analytics_processing.handler.handler"
  runtime          = "python3.12"
  timeout          = 900
  memory_size      = 2048

  environment {
    variables = local.processing_env
  }
}

resource "aws_cloudwatch_log_group" "processing_lambda" {
  name              = "/aws/lambda/${local.processing_name}"
  retention_in_days = 90
  kms_key_id        = var.kms_key_arn
}

# Trigger: a sync manifest lands in the raw zone.
resource "aws_cloudwatch_event_target" "manifest_arrived_processing" {
  count = var.deploy_processing_lambda ? 1 : 0
  rule  = aws_cloudwatch_event_rule.manifest_arrived.name
  arn   = aws_lambda_function.processing[0].arn
}

resource "aws_lambda_permission" "allow_manifest_arrived" {
  count         = var.deploy_processing_lambda ? 1 : 0
  statement_id  = "AllowManifestArrived"
  action        = "lambda:InvokeFunction"
  function_name = aws_lambda_function.processing[0].function_name
  principal     = "events.amazonaws.com"
  source_arn    = aws_cloudwatch_event_rule.manifest_arrived.arn
}

# Trigger: the dashboard changed a setting that affects derived data (detail.scope = "all").
resource "aws_cloudwatch_event_rule" "recompute_requested" {
  name        = "garmin-analytics-recompute-requested"
  description = "Reprocess all activities after a settings change"
  event_pattern = jsonencode({
    source      = ["garmin-analytics.ui"]
    detail-type = ["RecomputeRequested"]
    detail      = { scope = ["all"] }
  })
}

# Trigger: the dashboard corrected an activity (detail.scope = "changed"). A normal run
# re-processes only the activities whose fingerprint (raw files + correction) changed.
resource "aws_cloudwatch_event_rule" "corrections_changed" {
  name        = "garmin-analytics-corrections-changed"
  description = "Reprocess corrected activities and rebuild the aggregates"
  event_pattern = jsonencode({
    source      = ["garmin-analytics.ui"]
    detail-type = ["RecomputeRequested"]
    detail      = { scope = ["changed"] }
  })
}

resource "aws_cloudwatch_event_target" "corrections_processing" {
  count = var.deploy_processing_lambda ? 1 : 0
  rule  = aws_cloudwatch_event_rule.corrections_changed.name
  arn   = aws_lambda_function.processing[0].arn
  input = jsonencode({ mode = "sync" })
}

resource "aws_lambda_permission" "allow_corrections_changed" {
  count         = var.deploy_processing_lambda ? 1 : 0
  statement_id  = "AllowCorrectionsChanged"
  action        = "lambda:InvokeFunction"
  function_name = aws_lambda_function.processing[0].function_name
  principal     = "events.amazonaws.com"
  source_arn    = aws_cloudwatch_event_rule.corrections_changed.arn
}

resource "aws_cloudwatch_event_target" "recompute_processing" {
  count = var.deploy_processing_lambda ? 1 : 0
  rule  = aws_cloudwatch_event_rule.recompute_requested.name
  arn   = aws_lambda_function.processing[0].arn
  input = jsonencode({ mode = "recompute" })
}

resource "aws_lambda_permission" "allow_recompute_requested" {
  count         = var.deploy_processing_lambda ? 1 : 0
  statement_id  = "AllowRecomputeRequested"
  action        = "lambda:InvokeFunction"
  function_name = aws_lambda_function.processing[0].function_name
  principal     = "events.amazonaws.com"
  source_arn    = aws_cloudwatch_event_rule.recompute_requested.arn
}

# ── Compaction Lambda (weekly) ───────────────────────────────────────────────

resource "aws_lambda_function" "compaction" {
  count             = var.deploy_processing_lambda ? 1 : 0
  function_name     = local.compaction_name
  role              = aws_iam_role.processing_lambda.arn
  package_type      = "Zip"
  s3_bucket         = aws_s3_object.processing_package[0].bucket
  s3_key            = aws_s3_object.processing_package[0].key
  s3_object_version = aws_s3_object.processing_package[0].version_id
  source_code_hash  = filebase64sha256(var.processing_zip_path)
  handler          = "garmin_analytics_processing.handler.compaction_handler"
  runtime          = "python3.12"
  timeout          = 900
  memory_size      = 3008

  environment {
    variables = local.processing_env
  }
}

resource "aws_cloudwatch_log_group" "compaction_lambda" {
  name              = "/aws/lambda/${local.compaction_name}"
  retention_in_days = 90
  kms_key_id        = var.kms_key_arn
}

resource "aws_iam_role_policy" "scheduler_compaction" {
  count = var.deploy_processing_lambda ? 1 : 0
  name  = "garmin-analytics-scheduler-invoke-compaction"
  role  = aws_iam_role.scheduler.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect   = "Allow"
      Action   = "lambda:InvokeFunction"
      Resource = aws_lambda_function.compaction[0].arn
    }]
  })
}

resource "aws_scheduler_schedule" "weekly_compaction" {
  count       = var.deploy_processing_lambda ? 1 : 0
  name        = "garmin-analytics-weekly-compaction"
  description = "Compact curated Iceberg tables and expire old snapshots"

  flexible_time_window {
    mode = "OFF"
  }

  schedule_expression          = "cron(0 4 ? * SUN *)"
  schedule_expression_timezone = "Europe/Paris"

  target {
    arn      = aws_lambda_function.compaction[0].arn
    role_arn = aws_iam_role.scheduler.arn
    input    = jsonencode({})
  }
}
