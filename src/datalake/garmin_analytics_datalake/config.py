"""Dashboard configuration, read from environment variables.

`scripts\\run_dashboard.cmd` loads them from `dashboard.env` (git-ignored).
"""

from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import dataclass

DEFAULT_PROFILE = "garmin-dashboard"
DEFAULT_REGION = "eu-central-1"


class ConfigError(Exception):
    """The dashboard is not configured correctly; the message says how to fix it."""


@dataclass(frozen=True)
class DashboardConfig:
    lake_bucket: str
    profile: str = DEFAULT_PROFILE
    region: str = DEFAULT_REGION
    glue_database: str = "garmin_analytics"
    sync_state_table: str = "garmin-analytics-sync-state"
    sync_requests_table: str = "garmin-analytics-sync-requests"
    settings_table: str = "garmin-analytics-settings"
    overrides_table: str = "garmin-analytics-pr-overrides"
    catalog_ttl_s: float = 1200.0
    """Rebuild the Iceberg catalog this often, so its temporary keys never expire."""

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> DashboardConfig:
        source = os.environ if env is None else env
        bucket = source.get("GARMIN_LAKE_BUCKET", "").strip()
        if not bucket:
            raise ConfigError(
                "GARMIN_LAKE_BUCKET is not set. Copy dashboard.env.example to "
                "dashboard.env and fill it in."
            )
        # A dedicated variable, not AWS_PROFILE: the shell's default profile may be an
        # administrator profile, and the dashboard must only ever use its own role.
        profile = source.get("GARMIN_AWS_PROFILE", "").strip() or DEFAULT_PROFILE
        region = source.get("GARMIN_AWS_REGION", "").strip() or DEFAULT_REGION
        return cls(lake_bucket=bucket, profile=profile, region=region)
