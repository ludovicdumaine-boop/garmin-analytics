# Module: compute (P1 scope)
# Creates: ECR repository, ingestion Lambda (container image),
#          IAM execution role, EventBridge Scheduler rule (24 h),
#          EventBridge rule for "sync-requested" UI trigger,
#          EventBridge rule to trigger processing on sync-manifest arrival.
#
# The Lambda function is gated on var.deploy_ingestion_lambda (default false).
# Deploy infrastructure first, push the image, then re-apply with
# -var="deploy_ingestion_lambda=true".

data "aws_caller_identity" "current" {}
data "aws_region" "current" {}

# ── IAM: ingestion Lambda execution role ─────────────────────────────────────

resource "aws_iam_role" "ingestion_lambda" {
  name = "garmin-analytics-ingestion-lambda"

  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect    = "Allow"
      Principal = { Service = "lambda.amazonaws.com" }
      Action    = "sts:AssumeRole"
    }]
  })
}

resource "aws_iam_role_policy_attachment" "ingestion_basic_exec" {
  role       = aws_iam_role.ingestion_lambda.name
  policy_arn = "arn:aws:iam::aws:policy/service-role/AWSLambdaBasicExecutionRole"
}

resource "aws_iam_role_policy" "ingestion_lambda_inline" {
  name = "garmin-analytics-ingestion-inline"
  role = aws_iam_role.ingestion_lambda.id

  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Sid    = "S3RawWrite"
        Effect = "Allow"
        Action = [
          "s3:PutObject",
          "s3:GetObject",
          "s3:ListBucket"
        ]
        Resource = [
          "${var.lake_bucket_arn}/raw/*",
          var.lake_bucket_arn
        ]
      },
      {
        Sid    = "KMSDataKey"
        Effect = "Allow"
        Action = [
          "kms:GenerateDataKey",
          "kms:Decrypt"
        ]
        Resource = var.kms_key_arn
      },
      {
        Sid    = "SecretsRead"
        Effect = "Allow"
        Action = [
          "secretsmanager:GetSecretValue",
          "secretsmanager:PutSecretValue",
          "secretsmanager:UpdateSecret"
        ]
        Resource = [
          var.garmin_api_key_secret_arn,
          var.garmin_bearer_token_secret_arn
        ]
      },
      {
        Sid    = "DynamoDBSyncState"
        Effect = "Allow"
        Action = [
          "dynamodb:GetItem",
          "dynamodb:PutItem",
          "dynamodb:UpdateItem",
          "dynamodb:DeleteItem",
          "dynamodb:Query"
        ]
        Resource = [
          var.sync_state_table_arn,
          var.sync_requests_table_arn
        ]
      },
      {
        Sid      = "EventBridgePut"
        Effect   = "Allow"
        Action   = "events:PutEvents"
        Resource = "arn:aws:events:${data.aws_region.current.name}:${data.aws_caller_identity.current.account_id}:event-bus/default"
      }
    ]
  })
}

# ── Lambda function (zip package) ────────────────────────────────────────────
# Gated on var.deploy_ingestion_lambda. Set to true after running the build
# script (scripts/build_ingestion.cmd) which creates dist/ingestion.zip.

resource "aws_lambda_function" "ingestion" {
  count            = var.deploy_ingestion_lambda ? 1 : 0
  function_name    = "garmin-analytics-ingestion"
  role             = aws_iam_role.ingestion_lambda.arn
  package_type     = "Zip"
  filename         = var.ingestion_zip_path
  source_code_hash = filebase64sha256(var.ingestion_zip_path)
  handler          = "garmin_analytics_ingestion.handler.handler"
  runtime          = "python3.12"
  timeout          = 900
  memory_size      = 512

  # Overlapping runs are prevented by a DynamoDB lock in the handler, not by
  # reserved concurrency: this account's concurrency limit (10) leaves none
  # to reserve.

  environment {
    variables = {
      LAKE_BUCKET                    = var.lake_bucket_name
      GARMIN_API_KEY_SECRET_ARN      = var.garmin_api_key_secret_arn
      GARMIN_BEARER_TOKEN_SECRET_ARN = var.garmin_bearer_token_secret_arn
      SYNC_STATE_TABLE               = var.sync_state_table_name
      SYNC_REQUESTS_TABLE            = var.sync_requests_table_name
      AWS_REGION_NAME                = data.aws_region.current.name
      LOG_LEVEL                      = "INFO"
    }
  }

  # No VPC — runs outside any VPC by design (architecture §3.1).
}

# CloudWatch log group — created regardless of Lambda deploy status so logs
# are ready the moment the function first runs.
resource "aws_cloudwatch_log_group" "ingestion_lambda" {
  name              = "/aws/lambda/garmin-analytics-ingestion"
  retention_in_days = 90
  kms_key_id        = var.kms_key_arn
}

# ── EventBridge Scheduler ─────────────────────────────────────────────────────

resource "aws_iam_role" "scheduler" {
  name = "garmin-analytics-scheduler"
  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect    = "Allow"
      Principal = { Service = "scheduler.amazonaws.com" }
      Action    = "sts:AssumeRole"
    }]
  })
}

resource "aws_iam_role_policy" "scheduler_inline" {
  count = var.deploy_ingestion_lambda ? 1 : 0
  name  = "garmin-analytics-scheduler-invoke"
  role  = aws_iam_role.scheduler.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect   = "Allow"
      Action   = "lambda:InvokeFunction"
      Resource = aws_lambda_function.ingestion[0].arn
    }]
  })
}

resource "aws_scheduler_schedule" "daily_sync" {
  count       = var.deploy_ingestion_lambda ? 1 : 0
  name        = "garmin-analytics-daily-sync"
  description = "Trigger incremental Garmin sync every 24 hours"

  flexible_time_window {
    mode                      = "FLEXIBLE"
    maximum_window_in_minutes = 60
  }

  schedule_expression          = var.sync_schedule_expression
  schedule_expression_timezone = "Europe/Paris"

  target {
    arn      = aws_lambda_function.ingestion[0].arn
    role_arn = aws_iam_role.scheduler.arn
    input = jsonencode({
      mode   = "incremental"
      run_id = ""
    })
  }
}

# ── EventBridge rule: "sync-requested" from the UI ───────────────────────────

resource "aws_cloudwatch_event_rule" "sync_requested" {
  name        = "garmin-analytics-sync-requested"
  description = "Route manual sync-requested events to the ingestion Lambda"
  event_pattern = jsonencode({
    source      = ["garmin-analytics.ui"]
    detail-type = ["SyncRequested"]
  })
}

resource "aws_cloudwatch_event_target" "sync_requested_lambda" {
  count = var.deploy_ingestion_lambda ? 1 : 0
  rule  = aws_cloudwatch_event_rule.sync_requested.name
  arn   = aws_lambda_function.ingestion[0].arn
  input_transformer {
    input_paths = {
      request_id = "$.detail.request_id"
    }
    input_template = <<-EOT
      {
        "mode": "incremental",
        "run_id": "<request_id>"
      }
    EOT
  }
}

resource "aws_lambda_permission" "allow_sync_requested_eventbridge" {
  count         = var.deploy_ingestion_lambda ? 1 : 0
  statement_id  = "AllowSyncRequestedEventBridge"
  action        = "lambda:InvokeFunction"
  function_name = aws_lambda_function.ingestion[0].function_name
  principal     = "events.amazonaws.com"
  source_arn    = aws_cloudwatch_event_rule.sync_requested.arn
}

resource "aws_lambda_permission" "allow_scheduler" {
  count         = var.deploy_ingestion_lambda ? 1 : 0
  statement_id  = "AllowScheduler"
  action        = "lambda:InvokeFunction"
  function_name = aws_lambda_function.ingestion[0].function_name
  principal     = "scheduler.amazonaws.com"
  source_arn    = aws_scheduler_schedule.daily_sync[0].arn
}

# ── EventBridge rule: processing trigger on manifest arrival (P2 stub) ────────

resource "aws_cloudwatch_event_rule" "manifest_arrived" {
  name        = "garmin-analytics-manifest-arrived"
  description = "Trigger processing Lambda when a sync manifest lands in S3 raw zone"
  event_pattern = jsonencode({
    source      = ["aws.s3"]
    detail-type = ["Object Created"]
    detail = {
      bucket = { name = [var.lake_bucket_name] }
      object = { key = [{ prefix = "raw/manifest/" }] }
    }
  })
}

# Its target (the processing Lambda) is in processing.tf.
