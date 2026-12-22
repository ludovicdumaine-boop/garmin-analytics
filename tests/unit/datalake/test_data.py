"""Table and stream reading with fake catalog and S3 (needs polars and pyarrow)."""
from __future__ import annotations

import io
from datetime import date
from typing import Any

import pytest

pl = pytest.importorskip("polars")
pa = pytest.importorskip("pyarrow")
pq = pytest.importorskip("pyarrow.parquet")

from garmin_analytics_datalake.config import DashboardConfig  # noqa: E402
from garmin_analytics_datalake.data import DashboardData  # noqa: E402


class FakeScan:
    def __init__(self, table: Any) -> None:
        self._table = table

    def to_arrow(self) -> Any:
        return self._table


class FakeIcebergTable:
    def __init__(self, table: Any, failures: list[Exception]) -> None:
        self._table = table
        self._failures = failures

    def scan(self) -> FakeScan:
        if self._failures:
            raise self._failures.pop(0)
        return FakeScan(self._table)


class FakeCatalog:
    def __init__(self, tables: dict[str, Any], failures: list[Exception] | None = None) -> None:
        self._tables = tables
        self._failures = failures or []
        self.loaded: list[tuple[str, str]] = []

    def load_table(self, identifier: tuple[str, str]) -> FakeIcebergTable:
        self.loaded.append(identifier)
        return FakeIcebergTable(self._tables[identifier[1]], self._failures)


class FakeProvider:
    def __init__(self, catalog: FakeCatalog) -> None:
        self.catalog = catalog
        self.invalidated = 0

    def get(self) -> FakeCatalog:
        return self.catalog

    def invalidate(self) -> None:
        self.invalidated += 1


class FakeS3:
    def __init__(self, objects: dict[str, bytes]) -> None:
        self.objects = objects

    def list_objects_v2(self, Bucket: str, Prefix: str, MaxKeys: int) -> dict[str, int]:  # noqa: N803
        return {"KeyCount": sum(1 for key in self.objects if key.startswith(Prefix))}

    def get_object(self, Bucket: str, Key: str) -> dict[str, io.BytesIO]:  # noqa: N803
        return {"Body": io.BytesIO(self.objects[Key])}


def _tables() -> dict[str, Any]:
    return {
        "activities": pa.table(
            {
                "activity_id": [1, 2, 3],
                "sport_group": ["running", "cycling", "running"],
                "start_date_local": [date(2026, 1, 1), date(2026, 1, 2), date(2026, 1, 3)],
                "deleted": [False, False, True],
            }
        ),
        "activity_metrics": pa.table(
            {
                "activity_id": [1, 2, 3],
                "sport_group": ["running", "cycling", "running"],
                "start_date_local": [date(2026, 1, 1), date(2026, 1, 2), date(2026, 1, 3)],
                "trimp": [80.0, None, 50.0],
            }
        ),
    }


def _data(catalog: FakeCatalog, s3: FakeS3 | None = None) -> tuple[DashboardData, FakeProvider]:
    provider = FakeProvider(catalog)
    config = DashboardConfig(lake_bucket="lake")
    return DashboardData(config, provider, s3 or FakeS3({})), provider  # type: ignore[arg-type]


def test_activities_joins_metrics_and_drops_deleted() -> None:
    data, _ = _data(FakeCatalog(_tables()))
    frame = data.activities()
    assert frame["activity_id"].to_list() == [1, 2]
    assert frame["trimp"].to_list() == [80.0, None]
    # Columns present in both tables appear once.
    assert frame.columns.count("sport_group") == 1
    assert frame.columns.count("start_date_local") == 1


def test_load_all_returns_the_four_tables_the_pages_need() -> None:
    tables = _tables()
    tables["daily_metrics"] = pa.table({"date": [date(2026, 1, 1)], "resting_hr": [52.0]})
    tables["training_load"] = pa.table({"date": [date(2026, 1, 1)], "sport_group": ["all"]})
    tables["volume"] = pa.table({"week_start": [date(2025, 12, 29)], "sport_group": ["all"]})
    data, _ = _data(FakeCatalog(tables))

    loaded = data.load_all()

    assert set(loaded) == {"activities", "daily_metrics", "training_load", "volume"}
    assert loaded["activities"]["activity_id"].to_list() == [1, 2]
    assert loaded["daily_metrics"].height == 1


def test_tables_are_read_from_the_configured_glue_database() -> None:
    catalog = FakeCatalog(_tables())
    _data(catalog)[0].activities()
    assert ("garmin_analytics", "activities") in catalog.loaded


def test_expired_credentials_rebuild_the_catalog_and_retry_once() -> None:
    catalog = FakeCatalog(_tables(), failures=[OSError("The security token has expired")])
    data, provider = _data(catalog)
    assert data.activities().height == 2
    assert provider.invalidated == 1


def test_other_errors_are_not_retried() -> None:
    catalog = FakeCatalog(_tables(), failures=[OSError("AWS Error ACCESS_DENIED")])
    data, provider = _data(catalog)
    with pytest.raises(OSError, match="ACCESS_DENIED"):
        data.activities()
    assert provider.invalidated == 0


def test_stream_key_uses_the_local_start_date() -> None:
    key = DashboardData.stream_key(22239999488, date(2026, 3, 20))
    assert key == "validated/activities/2026/03/22239999488/streams.parquet"


def test_activity_stream_reads_the_parquet_file() -> None:
    buffer = io.BytesIO()
    pq.write_table(pa.table({"t_offset_s": [0.0, 5.0], "hr": [100.0, 110.0]}), buffer)
    key = DashboardData.stream_key(7, date(2026, 3, 20))
    data, _ = _data(FakeCatalog({}), FakeS3({key: buffer.getvalue()}))
    stream = data.activity_stream(7, date(2026, 3, 20))
    assert stream is not None
    assert stream["hr"].to_list() == [100.0, 110.0]


def test_activity_without_a_stream_gives_none() -> None:
    data, _ = _data(FakeCatalog({}), FakeS3({}))
    assert data.activity_stream(7, date(2026, 3, 20)) is None
