"""The prepared tables and per-activity streams, as Polars DataFrames.

Everything returned is small enough to hold in memory (about 2,200 activities,
4,400 days, 28,000 load rows). Caching is the caller's job (Streamlit's
`st.cache_data`), so this module stays stateless apart from the catalog.

Tables are read in parallel: each read is mostly waiting for AWS, so several
at once take about as long as the slowest one.
"""

from __future__ import annotations

import io
import json
from collections.abc import Callable, Sequence
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from typing import Any, TypeVar

import polars as pl
import pyarrow.parquet as pq
from botocore.exceptions import ClientError

from .catalog import CatalogProvider
from .config import DashboardConfig

T = TypeVar("T")


class DashboardData:
    def __init__(self, config: DashboardConfig, catalogs: CatalogProvider, s3_client: Any) -> None:
        self._config = config
        self._catalogs = catalogs
        self._s3 = s3_client

    # ── Tables ───────────────────────────────────────────────────────────────

    def load_all(self) -> dict[str, pl.DataFrame]:
        """All four tables the pages need: activities, daily_metrics, training_load, volume."""
        tables = self._tables(
            ("activities", "activity_metrics", "daily_metrics", "training_load", "volume")
        )
        return {
            "activities": self._join_activities(tables["activities"], tables["activity_metrics"]),
            "daily_metrics": tables["daily_metrics"],
            "training_load": tables["training_load"],
            "volume": tables["volume"],
        }

    def activities(self) -> pl.DataFrame:
        """One row per activity (not deleted), with its metrics (TRIMP, zones, best efforts)."""
        tables = self._tables(("activities", "activity_metrics"))
        return self._join_activities(tables["activities"], tables["activity_metrics"])

    def daily_metrics(self) -> pl.DataFrame:
        return self._table("daily_metrics")

    def training_load(self) -> pl.DataFrame:
        return self._table("training_load")

    def volume(self) -> pl.DataFrame:
        return self._table("volume")

    @staticmethod
    def _join_activities(activities: pl.DataFrame, metrics: pl.DataFrame) -> pl.DataFrame:
        metrics = metrics.drop(["start_date_local", "sport_group"])
        joined = activities.join(metrics, on="activity_id", how="left")
        return joined.filter(~pl.col("deleted").fill_null(False))

    def _tables(self, names: Sequence[str]) -> dict[str, pl.DataFrame]:
        with ThreadPoolExecutor(max_workers=len(names)) as pool:
            futures = {name: pool.submit(self._table, name) for name in names}
            return {name: future.result() for name, future in futures.items()}

    def _table(self, name: str) -> pl.DataFrame:
        def load() -> pl.DataFrame:
            catalog = self._catalogs.get()
            table = catalog.load_table((self._config.glue_database, name))
            return pl.from_arrow(table.scan().to_arrow())

        return self._retry_if_expired(load)

    # ── Streams ──────────────────────────────────────────────────────────────

    @staticmethod
    def stream_key(activity_id: int, start_date_local: date) -> str:
        """Where Stage A wrote this activity's stream (by the activity's local start date)."""
        return (
            f"validated/activities/{start_date_local.year:04d}/{start_date_local.month:02d}"
            f"/{activity_id}/streams.parquet"
        )

    def activity_stream(self, activity_id: int, start_date_local: date) -> pl.DataFrame | None:
        """The per-sample data of one activity, or None if it has no stream.

        Existence is checked with a prefix listing, not by catching a 404: without
        unrestricted ListBucket, S3 answers 403 for a missing key.
        """
        key = self.stream_key(activity_id, start_date_local)
        listing = self._s3.list_objects_v2(Bucket=self._config.lake_bucket, Prefix=key, MaxKeys=1)
        if listing.get("KeyCount", 0) == 0:
            return None
        body = self._s3.get_object(Bucket=self._config.lake_bucket, Key=key)["Body"].read()
        return pl.from_arrow(pq.read_table(io.BytesIO(body)))

    # ── Terrain (elevation from a terrain model) ─────────────────────────────

    TERRAIN_SUMMARY_KEY = "lake/terrain/summary.json"
    TERRAIN_COLUMNS = {
        "activity_id": pl.Int64,
        "terrain_status": pl.String,
        "terrain_gain_m": pl.Float64,
        "terrain_loss_m": pl.Float64,
        "garmin_stream_gain_m": pl.Float64,
        "garmin_stream_loss_m": pl.Float64,
        "terrain_offset_m": pl.Float64,
        "terrain_rms_diff_m": pl.Float64,
    }

    def terrain_summary(self) -> pl.DataFrame:
        """Per-activity terrain results. Empty (with the right columns) until the terrain step has run."""
        try:
            body = self._s3.get_object(
                Bucket=self._config.lake_bucket, Key=self.TERRAIN_SUMMARY_KEY
            )["Body"].read()
        except ClientError as exc:
            # Without unrestricted ListBucket, S3 answers 403 for a key that does not exist.
            if exc.response["Error"]["Code"] in ("NoSuchKey", "404", "AccessDenied"):
                return pl.DataFrame(schema=self.TERRAIN_COLUMNS)
            raise
        entries = json.loads(body).get("activities", {})
        rows = [
            {
                "activity_id": int(activity_id),
                "terrain_status": entry.get("status"),
                "terrain_gain_m": entry.get("terrain_gain_m"),
                "terrain_loss_m": entry.get("terrain_loss_m"),
                "garmin_stream_gain_m": entry.get("garmin_stream_gain_m"),
                "garmin_stream_loss_m": entry.get("garmin_stream_loss_m"),
                "terrain_offset_m": entry.get("offset_m"),
                "terrain_rms_diff_m": entry.get("rms_diff_m"),
            }
            for activity_id, entry in entries.items()
        ]
        return pl.DataFrame(rows, schema=self.TERRAIN_COLUMNS)

    def terrain_profile(self, activity_id: int, start_date_local: date) -> pl.DataFrame | None:
        """Terrain height for each row of the activity's stream, or None if not computed."""
        stream_key = self.stream_key(activity_id, start_date_local)
        key = stream_key.removesuffix("streams.parquet") + "terrain.parquet"
        listing = self._s3.list_objects_v2(Bucket=self._config.lake_bucket, Prefix=key, MaxKeys=1)
        if listing.get("KeyCount", 0) == 0:
            return None
        body = self._s3.get_object(Bucket=self._config.lake_bucket, Key=key)["Body"].read()
        return pl.from_arrow(pq.read_table(io.BytesIO(body)))

    # ── Helpers ──────────────────────────────────────────────────────────────

    def _retry_if_expired(self, call: Callable[[], T]) -> T:
        """Run `call`; if the temporary keys expired, rebuild the catalog and run it once more."""
        try:
            return call()
        except Exception as exc:  # noqa: BLE001 - pyiceberg/pyarrow raise assorted types.
            if "expired" not in str(exc).lower():
                raise
            self._catalogs.invalidate()
            return call()
