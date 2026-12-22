# Bootstrap — creates the S3 bucket and DynamoDB table used by Terraform
# remote state. Run once manually with local state, then migrate.
#
# Usage:
#   cd infra/bootstrap
#   terraform init
#   terraform apply -var="state_bucket_name=<your-unique-name>"
#   # Then configure the backend in environments/prod/backend.tf and run
#   # terraform init -migrate-state in that directory.

terraform {
  required_version = ">= 1.9"
  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = "~> 5.0"
    }
  }
}

variable "state_bucket_name" {
  description = "Globally unique name for the Terraform state S3 bucket."
  type        = string
}

variable "aws_region" {
  description = "AWS region."
  type        = string
  default     = "eu-central-1"
}

provider "aws" {
  region = var.aws_region
  default_tags {
    tags = {
      Project     = "garmin-analytics"
      Environment = "bootstrap"
      ManagedBy   = "terraform"
    }
  }
}

resource "aws_s3_bucket" "tf_state" {
  bucket = var.state_bucket_name
  # Prevent accidental deletion of the state bucket.
  lifecycle {
    prevent_destroy = true
  }
}

resource "aws_s3_bucket_versioning" "tf_state" {
  bucket = aws_s3_bucket.tf_state.id
  versioning_configuration {
    status = "Enabled"
  }
}

resource "aws_s3_bucket_server_side_encryption_configuration" "tf_state" {
  bucket = aws_s3_bucket.tf_state.id
  rule {
    apply_server_side_encryption_by_default {
      sse_algorithm = "aws:kms"
    }
    bucket_key_enabled = true
  }
}

resource "aws_s3_bucket_public_access_block" "tf_state" {
  bucket                  = aws_s3_bucket.tf_state.id
  block_public_acls       = true
  block_public_policy     = true
  ignore_public_acls      = true
  restrict_public_buckets = true
}

resource "aws_dynamodb_table" "tf_lock" {
  name         = "garmin-analytics-tf-lock"
  billing_mode = "PAY_PER_REQUEST"
  hash_key     = "LockID"

  attribute {
    name = "LockID"
    type = "S"
  }

  server_side_encryption {
    enabled = true
  }
}

output "state_bucket_name" {
  value = aws_s3_bucket.tf_state.bucket
}

output "lock_table_name" {
  value = aws_dynamodb_table.tf_lock.name
}
