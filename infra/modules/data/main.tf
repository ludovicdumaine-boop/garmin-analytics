# Module: data
# Creates: KMS CMK, S3 data lake bucket (3 zones), Secrets Manager secrets,
#          DynamoDB operational-state tables, Glue catalog database.

# ── KMS ─────────────────────────────────────────────────────────────────────

data "aws_caller_identity" "current" {}
data "aws_region" "current" {}

resource "aws_kms_key" "data" {
  description             = "garmin-analytics data lake CMK"
  deletion_window_in_days = 30
  enable_key_rotation     = true

  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Sid    = "RootFullAccess"
        Effect = "Allow"
        Principal = {
          AWS = "arn:aws:iam::${data.aws_caller_identity.current.account_id}:root"
        }
        Action   = "kms:*"
        Resource = "*"
      },
      {
        Sid    = "AllowS3ServiceUse"
        Effect = "Allow"
        Principal = {
          Service = "s3.amazonaws.com"
        }
        Action = [
          "kms:GenerateDataKey",
          "kms:Decrypt"
        ]
        Resource = "*"
      },
      {
        Sid    = "AllowCloudWatchLogs"
        Effect = "Allow"
        Principal = {
          Service = "logs.${data.aws_region.current.name}.amazonaws.com"
        }
        Action = [
          "kms:Encrypt",
          "kms:Decrypt",
          "kms:ReEncrypt*",
          "kms:GenerateDataKey*",
          "kms:DescribeKey"
        ]
        Resource = "*"
        Condition = {
          ArnLike = {
            "kms:EncryptionContext:aws:logs:arn" = "arn:aws:logs:${data.aws_region.current.name}:${data.aws_caller_identity.current.account_id}:*"
          }
        }
      }
    ]
  })
}

resource "aws_kms_alias" "data" {
  name          = "alias/garmin-analytics-data"
  target_key_id = aws_kms_key.data.key_id
}

# ── S3 data lake bucket ──────────────────────────────────────────────────────

resource "aws_s3_bucket" "lake" {
  bucket = var.lake_bucket_name

  lifecycle {
    prevent_destroy = true
  }
}

resource "aws_s3_bucket_versioning" "lake" {
  bucket = aws_s3_bucket.lake.id
  versioning_configuration {
    status = "Enabled"
  }
}

resource "aws_s3_bucket_server_side_encryption_configuration" "lake" {
  bucket = aws_s3_bucket.lake.id
  rule {
    apply_server_side_encryption_by_default {
      sse_algorithm     = "aws:kms"
      kms_master_key_id = aws_kms_key.data.arn
    }
    bucket_key_enabled = true
  }
}

resource "aws_s3_bucket_public_access_block" "lake" {
  bucket                  = aws_s3_bucket.lake.id
  block_public_acls       = true
  block_public_policy     = true
  ignore_public_acls      = true
  restrict_public_buckets = true
}

# Bucket policy: deny any unencrypted PUT and deny non-TLS requests.
resource "aws_s3_bucket_policy" "lake" {
  bucket = aws_s3_bucket.lake.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Sid       = "DenyUnencryptedPuts"
        Effect    = "Deny"
        Principal = "*"
        Action    = "s3:PutObject"
        Resource  = "${aws_s3_bucket.lake.arn}/*"
        # Deny only uploads that explicitly ask for a different encryption: the
        # header is present (Null = false) AND is not aws:kms. Uploads with no
        # header (pyiceberg/pyarrow writes) get the bucket's default SSE-KMS.
        # Do not use StringNotEqualsIfExists here: a missing header makes it true.
        Condition = {
          StringNotEquals = {
            "s3:x-amz-server-side-encryption" = "aws:kms"
          }
          Null = {
            "s3:x-amz-server-side-encryption" = "false"
          }
        }
      },
      {
        Sid       = "DenyNonTLS"
        Effect    = "Deny"
        Principal = "*"
        Action    = "s3:*"
        Resource = [
          aws_s3_bucket.lake.arn,
          "${aws_s3_bucket.lake.arn}/*"
        ]
        Condition = {
          Bool = {
            "aws:SecureTransport" = "false"
          }
        }
      }
    ]
  })
}

# S3 event notification → EventBridge for the sync manifest trigger.
# Processing depends on this. The EventBridge rule lives in the compute module.
resource "aws_s3_bucket_notification" "lake" {
  bucket      = aws_s3_bucket.lake.id
  eventbridge = true
}

# Lifecycle: expire incomplete multipart uploads after 7 days.
resource "aws_s3_bucket_lifecycle_configuration" "lake" {
  bucket = aws_s3_bucket.lake.id
  rule {
    id     = "abort-incomplete-multipart"
    status = "Enabled"
    abort_incomplete_multipart_upload {
      days_after_initiation = 7
    }
    filter {}
  }
}

# ── Secrets Manager ──────────────────────────────────────────────────────────
# The personal API key already exists in Secrets Manager as "GarminLD"
# (created manually by the user). Terraform imports it as a data source
# so the Lambda IAM policy can reference its ARN — Terraform does not
# manage or overwrite the secret value.

data "aws_secretsmanager_secret" "garmin_api_key" {
  name = "GarminLD"
}

# Bearer token cache: the Lambda exchanges the API key for a 24-hour JWT
# and writes it here so warm invocations skip the token exchange.
resource "aws_secretsmanager_secret" "garmin_bearer_token" {
  name                    = "garmin-analytics/garmin-bearer-token"
  description             = "Cached Garmin Connect Personal API bearer token (24-hour JWT)"
  kms_key_id              = aws_kms_key.data.arn
  recovery_window_in_days = 7
}

resource "aws_secretsmanager_secret_version" "garmin_bearer_token_placeholder" {
  secret_id     = aws_secretsmanager_secret.garmin_bearer_token.id
  secret_string = "{}"

  lifecycle {
    ignore_changes = [secret_string]
  }
}

# ── DynamoDB operational-state tables ────────────────────────────────────────

# sync_state: one item per sync run + a "current" bookmark item.
resource "aws_dynamodb_table" "sync_state" {
  name         = "garmin-analytics-sync-state"
  billing_mode = "PAY_PER_REQUEST"
  hash_key     = "pk"
  range_key    = "sk"

  attribute {
    name = "pk"
    type = "S"
  }
  attribute {
    name = "sk"
    type = "S"
  }

  server_side_encryption {
    enabled = true
  }

  point_in_time_recovery {
    enabled = true
  }
}

# settings: single-item table (pk = "settings", sk = "v1").
resource "aws_dynamodb_table" "settings" {
  name         = "garmin-analytics-settings"
  billing_mode = "PAY_PER_REQUEST"
  hash_key     = "pk"
  range_key    = "sk"

  attribute {
    name = "pk"
    type = "S"
  }
  attribute {
    name = "sk"
    type = "S"
  }

  server_side_encryption {
    enabled = true
  }

  point_in_time_recovery {
    enabled = true
  }
}

# pr_overrides: user-invalidated personal records (pk = record_key, sk = "override").
resource "aws_dynamodb_table" "pr_overrides" {
  name         = "garmin-analytics-pr-overrides"
  billing_mode = "PAY_PER_REQUEST"
  hash_key     = "pk"
  range_key    = "sk"

  attribute {
    name = "pk"
    type = "S"
  }
  attribute {
    name = "sk"
    type = "S"
  }

  server_side_encryption {
    enabled = true
  }

  point_in_time_recovery {
    enabled = true
  }
}

# sync_requests: written by the UI "Sync now" button, consumed by the ingestion Lambda.
resource "aws_dynamodb_table" "sync_requests" {
  name         = "garmin-analytics-sync-requests"
  billing_mode = "PAY_PER_REQUEST"
  hash_key     = "pk"
  range_key    = "sk"

  attribute {
    name = "pk"
    type = "S"
  }
  attribute {
    name = "sk"
    type = "S"
  }

  # Items expire after 24 h (TTL field: ttl_epoch).
  ttl {
    attribute_name = "ttl_epoch"
    enabled        = true
  }

  server_side_encryption {
    enabled = true
  }
}

# ── Artifacts bucket (Lambda packages) ───────────────────────────────────────
# Zips over 50 MB cannot be uploaded directly to Lambda and must come from S3.
# Separate from the lake so code and data have separate access rules. SSE-S3
# rather than the data key, so Lambda can read the packages without KMS grants.

resource "aws_s3_bucket" "artifacts" {
  bucket = "garmin-analytics-artifacts-${data.aws_caller_identity.current.account_id}"
}

resource "aws_s3_bucket_versioning" "artifacts" {
  bucket = aws_s3_bucket.artifacts.id
  versioning_configuration {
    status = "Enabled"
  }
}

resource "aws_s3_bucket_server_side_encryption_configuration" "artifacts" {
  bucket = aws_s3_bucket.artifacts.id
  rule {
    apply_server_side_encryption_by_default {
      sse_algorithm = "AES256"
    }
  }
}

resource "aws_s3_bucket_public_access_block" "artifacts" {
  bucket                  = aws_s3_bucket.artifacts.id
  block_public_acls       = true
  block_public_policy     = true
  ignore_public_acls      = true
  restrict_public_buckets = true
}

# Keep only the last 5 versions of each package.
resource "aws_s3_bucket_lifecycle_configuration" "artifacts" {
  bucket = aws_s3_bucket.artifacts.id
  rule {
    id     = "expire-old-packages"
    status = "Enabled"
    filter {}
    noncurrent_version_expiration {
      noncurrent_days           = 30
      newer_noncurrent_versions = 5
    }
  }
}

# ── Glue Data Catalog ────────────────────────────────────────────────────────

resource "aws_glue_catalog_database" "lake" {
  name        = "garmin_analytics"
  description = "Garmin Analytics curated Iceberg tables"
}
