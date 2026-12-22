"""Terrain Lambda configuration from environment variables (set by Terraform)."""

from __future__ import annotations

import os
from dataclasses import dataclass


@dataclass(frozen=True)
class TerrainConfig:
    lake_bucket: str
    sync_state_table: str
    aws_region_name: str = "eu-central-1"
    zoom: int = 14
    """Terrarium tile zoom level (14 is about 10 m per pixel at 48 degrees north)."""
    smooth_samples: int = 5
    """Moving-average window applied before counting gain and loss."""
    min_climb_m: float = 3.0
    """A rise or fall counts only after it exceeds this many metres."""
    stop_when_remaining_ms: int = 150_000
    """Stop starting new activities when the Lambda has less than this left."""

    @classmethod
    def from_env(cls) -> TerrainConfig:
        return cls(
            lake_bucket=os.environ["LAKE_BUCKET"],
            sync_state_table=os.environ["SYNC_STATE_TABLE"],
            aws_region_name=os.environ.get("AWS_REGION_NAME", "eu-central-1"),
            zoom=int(os.environ.get("TERRAIN_ZOOM", "14")),
            smooth_samples=int(os.environ.get("TERRAIN_SMOOTH_SAMPLES", "5")),
            min_climb_m=float(os.environ.get("TERRAIN_MIN_CLIMB_M", "3.0")),
            stop_when_remaining_ms=int(os.environ.get("STOP_WHEN_REMAINING_MS", "150000")),
        )

    @property
    def method_id(self) -> str:
        """Identifies the settings behind the stored results. A change recomputes everything."""
        return f"z{self.zoom}-s{self.smooth_samples}-c{self.min_climb_m:g}"
