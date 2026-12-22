"""Processing Lambda configuration from environment variables (set by Terraform)."""

from __future__ import annotations

from pydantic_settings import BaseSettings, SettingsConfigDict


class ProcessingConfig(BaseSettings):
    model_config = SettingsConfigDict(env_file=None, case_sensitive=False, frozen=True)

    lake_bucket: str
    sync_state_table: str
    glue_database: str
    settings_table: str = ""
    """Dashboard settings (zones, thresholds). Empty: defaults only."""
    overrides_table: str = ""
    """Dashboard activity corrections (sport). Empty: none."""
    aws_region_name: str = "eu-central-1"
    log_level: str = "INFO"

    batch_size: int = 50
    """Activities committed to Iceberg per transaction."""

    stop_when_remaining_ms: int = 180_000
    """Stop starting new work when the Lambda has less than this left (900 s timeout)."""

    trimp_sex: str = "male"
    """Selects the Banister TRIMP coefficients ('male' or 'female')."""
