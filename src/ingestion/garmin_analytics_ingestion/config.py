"""Ingestion Lambda configuration loaded from environment variables.

All values are injected by Terraform at deploy time.  No defaults contain
real resource names; missing required vars cause a startup failure rather
than a silent misconfiguration.
"""

from __future__ import annotations

from pydantic_settings import BaseSettings, SettingsConfigDict

# Base URL for the Garmin Connect Personal API.
GARMIN_API_BASE_URL = "https://personal.connectapi.garmin.com"
GARMIN_TOKEN_PATH = (
    "/personalapitoken-service/personal-api/personal-api-key/token"
)


class IngestionConfig(BaseSettings):
    """Runtime configuration for the ingestion Lambda.

    Every field maps to an environment variable of the same name
    (case-insensitive by pydantic-settings default).
    """

    model_config = SettingsConfigDict(
        env_file=None,
        case_sensitive=False,
        frozen=True,
    )

    # ── AWS resources ────────────────────────────────────────────────────────
    lake_bucket: str
    """S3 bucket hosting all three lake zones."""

    garmin_api_key_secret_arn: str
    """Secrets Manager ARN for the GarminLD personal API key (raw string)."""

    garmin_bearer_token_secret_arn: str
    """Secrets Manager ARN for the cached 24-hour bearer token."""

    sync_state_table: str
    """DynamoDB table name for sync bookmarks and run outcomes."""

    sync_requests_table: str
    """DynamoDB table name for UI-triggered sync requests."""

    aws_region_name: str = "eu-central-1"
    """AWS region."""

    # ── Behaviour ────────────────────────────────────────────────────────────
    log_level: str = "INFO"

    incremental_overlap_days: int = 3
    """Re-fetch activities from this many days before the last bookmark (FR-2.2)."""

    daily_metrics_overlap_days: int = 7
    """Re-fetch daily metrics for this many days to absorb retro-corrections (FR-3.2)."""

    max_activities_per_invocation: int = 500
    """Cap on activity downloads per run; a backfill needs further runs beyond it."""

    max_daily_calls_per_invocation: int = 400
    """Cap on daily-metric range calls per run (at about 1 call/s, roughly 7 minutes)."""

    metadata_recheck_days: int = 30
    """Compare the summaries of this many recent days with the stored ones; store edits (FR-2.2)."""

    retry_missing_every_days: int = 7
    """Retry downloads that failed (no file stored) this often."""

    retry_missing_max_attempts: int = 5
    """After this many failed retries an activity is marked as having no file."""
