# Terrain (P3.5): a Lambda that looks up terrain heights for each activity's GPS track
# (public Terrain Tiles on AWS Open Data) and stores them next to Garmin's altitude.
# Its own package (scripts/build_terrain.cmd), gated on var.deploy_terrain_lambda.

locals {
  terrain_name = "garmin-analytics-terrain"
  terrain_arn  = "arn:aws:lambda:${data.aws_region.current.name}:${data.aws_caller_identity.current.account_id}:function:${local.terrain_name}"
}

resource "aws_iam_role" "terrain_lambda" {
  name = "garmin-analytics-terrain-lambda"
  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect    = "Allow"
      Principal = { Service = "lambda.amazonaws.com" }
      Action    = "sts:AssumeRole"
    }]
  })
}

resource "aws_iam_role_policy_attachment" "terrain_basic_exec" {
  role       = aws_iam_role.terrain_lambda.name
  policy_arn = "arn:aws:iam::aws:policy/service-role/AWSLambdaBasicExecutionRole"
}

resource "aws_iam_role_policy" "terrain_lambda_inline" {
  name = "garmin-analytics-terrain-inline"
  role = aws_iam_role.terrain_lambda.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Sid      = "S3Read"
        Effect   = "Allow"
        Action   = ["s3:GetObject"]
        Resource = ["${var.lake_bucket_arn}/validated/activities/*", "${var.lake_bucket_arn}/lake/terrain/*"]
      },
      {
        Sid      = "S3Write"
        Effect   = "Allow"
        Action   = ["s3:PutObject"]
        Resource = ["${var.lake_bucket_arn}/validated/activities/*", "${var.lake_bucket_arn}/lake/terrain/*"]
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
        Sid      = "DynamoDBState"
        Effect   = "Allow"
        Action   = ["dynamodb:GetItem", "dynamodb:PutItem", "dynamodb:DeleteItem"]
        Resource = var.sync_state_table_arn
      },
      {
        # Self-invocation to continue a backlog in the next run.
        Sid      = "InvokeSelf"
        Effect   = "Allow"
        Action   = "lambda:InvokeFunction"
        Resource = local.terrain_arn
      }
    ]
  })
}

resource "aws_s3_object" "terrain_package" {
  count       = var.deploy_terrain_lambda ? 1 : 0
  bucket      = var.artifacts_bucket_name
  key         = "lambda/terrain.zip"
  source      = var.terrain_zip_path
  source_hash = filemd5(var.terrain_zip_path)
}

resource "aws_lambda_function" "terrain" {
  count             = var.deploy_terrain_lambda ? 1 : 0
  function_name     = local.terrain_name
  role              = aws_iam_role.terrain_lambda.arn
  package_type      = "Zip"
  s3_bucket         = aws_s3_object.terrain_package[0].bucket
  s3_key            = aws_s3_object.terrain_package[0].key
  s3_object_version = aws_s3_object.terrain_package[0].version_id
  source_code_hash  = filebase64sha256(var.terrain_zip_path)
  handler           = "garmin_analytics_terrain.handler.handler"
  runtime           = "python3.12"
  timeout           = 900
  memory_size       = 1536

  environment {
    variables = {
      LAKE_BUCKET      = var.lake_bucket_name
      SYNC_STATE_TABLE = var.sync_state_table_name
      AWS_REGION_NAME  = data.aws_region.current.name
      LOG_LEVEL        = "INFO"
      # Changing one of these three recomputes every activity on the next run.
      TERRAIN_ZOOM           = "14"
      TERRAIN_SMOOTH_SAMPLES = "5"
      TERRAIN_MIN_CLIMB_M    = "3"
    }
  }
}

resource "aws_cloudwatch_log_group" "terrain_lambda" {
  name              = "/aws/lambda/${local.terrain_name}"
  retention_in_days = 90
  kms_key_id        = var.kms_key_arn
}

# Trigger: processing saved its progress (it writes validated/_index.json after each batch).
resource "aws_cloudwatch_event_rule" "processing_progress" {
  name        = "garmin-analytics-processing-progress"
  description = "Run the terrain step when processing has written new activity streams"
  event_pattern = jsonencode({
    source      = ["aws.s3"]
    detail-type = ["Object Created"]
    detail = {
      bucket = { name = [var.lake_bucket_name] }
      object = { key = ["validated/_index.json"] }
    }
  })
}

resource "aws_cloudwatch_event_target" "processing_progress_terrain" {
  count = var.deploy_terrain_lambda ? 1 : 0
  rule  = aws_cloudwatch_event_rule.processing_progress.name
  arn   = aws_lambda_function.terrain[0].arn
}

resource "aws_lambda_permission" "allow_processing_progress" {
  count         = var.deploy_terrain_lambda ? 1 : 0
  statement_id  = "AllowProcessingProgress"
  action        = "lambda:InvokeFunction"
  function_name = aws_lambda_function.terrain[0].function_name
  principal     = "events.amazonaws.com"
  source_arn    = aws_cloudwatch_event_rule.processing_progress.arn
}

# Safety net: a daily run picks up anything the trigger missed.
resource "aws_iam_role_policy" "scheduler_terrain" {
  count = var.deploy_terrain_lambda ? 1 : 0
  name  = "garmin-analytics-scheduler-invoke-terrain"
  role  = aws_iam_role.scheduler.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect   = "Allow"
      Action   = "lambda:InvokeFunction"
      Resource = aws_lambda_function.terrain[0].arn
    }]
  })
}

resource "aws_scheduler_schedule" "daily_terrain" {
  count       = var.deploy_terrain_lambda ? 1 : 0
  name        = "garmin-analytics-daily-terrain"
  description = "Daily terrain run (safety net for the processing trigger)"

  flexible_time_window {
    mode = "OFF"
  }

  schedule_expression          = "cron(30 5 * * ? *)"
  schedule_expression_timezone = "Europe/Paris"

  target {
    arn      = aws_lambda_function.terrain[0].arn
    role_arn = aws_iam_role.scheduler.arn
    input    = jsonencode({})
  }
}
