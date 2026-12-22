terraform {
  required_version = ">= 1.9"
  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = "~> 5.0"
    }
  }

  # Remote state — populate after running infra/bootstrap.
  # Replace the bucket name and key before first apply.
  backend "s3" {
    bucket       = "garmin-run-grab"
    key          = "prod/terraform.tfstate"
    region       = "eu-central-1"
    encrypt      = true
    use_lockfile = true
  }
}

provider "aws" {
  region = var.aws_region
  default_tags {
    tags = {
      Project     = "garmin-analytics"
      Environment = "prod"
      ManagedBy   = "terraform"
    }
  }
}

