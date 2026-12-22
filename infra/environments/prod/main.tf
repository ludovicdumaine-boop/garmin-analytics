# Root module — prod environment
# Wires the data, compute, and ci modules together.

data "aws_caller_identity" "current" {}

module "data" {
  source           = "../../modules/data"
  lake_bucket_name = var.lake_bucket_name
}

module "compute" {
  source = "../../modules/compute"

  kms_key_arn                    = module.data.kms_key_arn
  lake_bucket_name               = module.data.lake_bucket_name
  lake_bucket_arn                = module.data.lake_bucket_arn
  garmin_api_key_secret_arn      = module.data.garmin_api_key_secret_arn
  garmin_bearer_token_secret_arn = module.data.garmin_bearer_token_secret_arn
  sync_state_table_name          = module.data.sync_state_table_name
  sync_state_table_arn           = module.data.sync_state_table_arn
  sync_requests_table_name       = module.data.sync_requests_table_name
  sync_requests_table_arn        = module.data.sync_requests_table_arn
  settings_table_name            = module.data.settings_table_name
  settings_table_arn             = module.data.settings_table_arn
  pr_overrides_table_name        = module.data.pr_overrides_table_name
  pr_overrides_table_arn         = module.data.pr_overrides_table_arn
  sync_schedule_expression       = var.sync_schedule_expression
  deploy_ingestion_lambda        = var.deploy_ingestion_lambda
  ingestion_zip_path             = var.ingestion_zip_path
  glue_database_name             = module.data.glue_database_name
  artifacts_bucket_name          = module.data.artifacts_bucket_name
  deploy_processing_lambda       = var.deploy_processing_lambda
  processing_zip_path            = var.processing_zip_path
  deploy_terrain_lambda          = var.deploy_terrain_lambda
  terrain_zip_path               = var.terrain_zip_path
}

module "dashboard_access" {
  source = "../../modules/dashboard_access"

  trusted_principal_arn   = var.dashboard_trusted_principal_arn
  lake_bucket_arn         = module.data.lake_bucket_arn
  kms_key_arn             = module.data.kms_key_arn
  glue_database_name      = module.data.glue_database_name
  sync_state_table_arn    = module.data.sync_state_table_arn
  settings_table_arn      = module.data.settings_table_arn
  pr_overrides_table_arn  = module.data.pr_overrides_table_arn
  sync_requests_table_arn = module.data.sync_requests_table_arn
}

# The P1 "ci" module (a GitHub Actions deployment role) was removed in P5: CI only
# runs the tests (.github/workflows/tests.yml) and needs no AWS access.

module "monitoring" {
  source = "../../modules/monitoring"

  alert_email             = var.alert_email
  sync_alert_after_days   = var.sync_alert_after_days
  compaction_stale_days   = var.compaction_stale_days
  lambda_function_names = {
    ingestion  = "garmin-analytics-ingestion"
    processing = "garmin-analytics-processing"
    terrain    = "garmin-analytics-terrain"
    compaction = "garmin-analytics-compaction"
  }
}
