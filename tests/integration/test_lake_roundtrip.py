"""Curated-table round trip against a local Iceberg catalog (SQLite + local folder).

Skipped where pyiceberg, pyarrow or SQLAlchemy are unavailable (for example on a
Python version without pyarrow wheels). Use a Python 3.12 environment to run it.
"""
from __future__ import annotations

from datetime import date, datetime, timezone
from pathlib import Path

import pytest

pytest.importorskip("pyarrow")
pytest.importorskip("sqlalchemy")
sql = pytest.importorskip("pyiceberg.catalog.sql")

from garmin_analytics_processing.lake import Lake  # noqa: E402


@pytest.fixture()
def lake(tmp_path: Path) -> Lake:
    catalog = sql.SqlCatalog(
        "test", uri=f"sqlite:///{tmp_path / 'catalog.db'}", warehouse=f"file://{tmp_path}"
    )
    catalog.create_namespace("garmin_analytics")
    return Lake(catalog, "garmin_analytics")


def _activity(activity_id: int, distance: float) -> dict:
    return {"activity_id": activity_id, "sport_group": "running", "distance_m": distance,
            "start_time": datetime(2026, 3, 20, 16, 20, tzinfo=timezone.utc),
            "start_date_local": date(2026, 3, 20), "deleted": False}


def test_reprocessing_replaces_instead_of_duplicating(lake: Lake) -> None:
    lake.replace_activities("activities", [_activity(1, 1000.0), _activity(2, 2000.0)], [1, 2])
    lake.replace_activities("activities", [_activity(1, 1500.0)], [1])
    rows = {r["activity_id"]: r for r in lake.read("activities", ("activity_id", "distance_m"))}
    assert rows == {1: {"activity_id": 1, "distance_m": 1500.0},
                    2: {"activity_id": 2, "distance_m": 2000.0}}


def test_streams_table_replaces_rows_and_is_unpartitioned(lake: Lake) -> None:
    sample = {"activity_id": 1, "start_time": datetime(2026, 3, 20, tzinfo=timezone.utc),
              "t_offset_s": 0.0, "hr": 120.0}
    lake.replace_activities("activity_streams", [sample, {**sample, "t_offset_s": 5.0}], [1])
    lake.replace_activities("activity_streams", [sample], [1])
    assert len(lake.read("activity_streams", ("activity_id",))) == 1
    # A partitioned table would need pyiceberg-core, which does not fit the Lambda package.
    assert lake.table("activity_streams").spec().is_unpartitioned()


def test_overwrite_aggregates(lake: Lake) -> None:
    row = {"week_start": date(2026, 3, 16), "iso_week": "2026-W12", "sport_group": "all",
           "count": 2}
    lake.overwrite("volume", [row])
    lake.overwrite("volume", [{**row, "count": 3}])
    assert lake.read("volume", ("count",)) == [{"count": 3}]
