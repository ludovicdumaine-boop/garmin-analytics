"""What the Overview shows, computed from small hand-built tables (needs polars)."""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone

import pytest

pl = pytest.importorskip("polars")

from dashboard_core import overview_logic as logic  # noqa: E402

TODAY = date(2026, 12, 17)  # A Thursday; this week started on Monday 2026-12-14.


def _load(rows: list[dict]) -> pl.DataFrame:
    return pl.DataFrame(rows, schema_overrides={"date": pl.Date})


def test_latest_load_picks_the_newest_row_of_the_group() -> None:
    frame = _load(
        [
            {"date": date(2026, 12, 15), "sport_group": "all", "acute": 1.0},
            {"date": date(2026, 12, 16), "sport_group": "all", "acute": 2.0},
            {"date": date(2026, 12, 17), "sport_group": "running", "acute": 9.0},
        ]
    )
    assert logic.latest_load(frame)["acute"] == 2.0
    assert logic.latest_load(frame, "running")["acute"] == 9.0
    assert logic.latest_load(frame, "hiking") is None


@pytest.mark.parametrize(
    ("acwr", "status"),
    [(None, "unknown"), (0.79, "below"), (0.8, "within"), (1.3, "within"), (1.31, "above")],
)
def test_acwr_status(acwr: float | None, status: str) -> None:
    assert logic.acwr_status(acwr) == status


def test_recent_coverage_counts_the_window_only() -> None:
    frame = _load(
        [
            {"date": TODAY - timedelta(days=40), "sport_group": "all", "activities": 5,
             "activities_with_trimp": 5},
            {"date": TODAY - timedelta(days=10), "sport_group": "all", "activities": 4,
             "activities_with_trimp": 1},
            {"date": TODAY, "sport_group": "all", "activities": 2, "activities_with_trimp": 2},
        ]
    )
    assert logic.recent_coverage(frame, TODAY) == (3, 6)


def test_recent_coverage_with_no_rows_is_zero() -> None:
    frame = _load([{"date": date(2020, 1, 1), "sport_group": "all", "activities": 1,
                    "activities_with_trimp": 1}])
    assert logic.recent_coverage(frame, TODAY) == (0, 0)


def test_load_series_keeps_the_last_90_days_of_all_sports() -> None:
    frame = _load(
        [
            {"date": TODAY - timedelta(days=d), "sport_group": group, "daily_trimp": 1.0,
             "acute": 1.0, "chronic": 1.0}
            for d in (0, 30, 89, 90, 200)
            for group in ("all", "running")
        ]
    )
    series = logic.load_series(frame, TODAY)
    assert series.height == 3  # days 0, 30 and 89 of 'all'
    assert series["date"].is_sorted()


def _volume() -> pl.DataFrame:
    this_week, last_week = date(2026, 12, 14), date(2026, 12, 7)
    rows = [
        {"week_start": this_week, "sport_group": "all", "count": 3, "distance_m": 30000.0,
         "duration_s": 9000.0, "elevation_gain_m": 300.0},
        {"week_start": this_week, "sport_group": "running", "count": 3, "distance_m": 30000.0,
         "duration_s": 9000.0, "elevation_gain_m": 300.0},
        {"week_start": last_week, "sport_group": "all", "count": 4, "distance_m": 60000.0,
         "duration_s": 18000.0, "elevation_gain_m": 900.0},
        {"week_start": last_week, "sport_group": "cycling", "count": 1, "distance_m": 40000.0,
         "duration_s": 5400.0, "elevation_gain_m": 500.0},
    ]
    return pl.DataFrame(rows, schema_overrides={"week_start": pl.Date})


def test_week_comparison_lists_all_first_then_active_sports() -> None:
    comparison = logic.week_comparison(_volume(), TODAY)
    assert [row["sport"] for row in comparison] == ["all", "running", "cycling"]
    assert comparison[0]["this"]["distance_m"] == 30000.0
    assert comparison[0]["last"]["distance_m"] == 60000.0
    cycling = comparison[2]
    assert cycling["this"]["count"] == 0.0  # Missing in the current week counts as zero.
    assert cycling["last"]["count"] == 1.0


def test_week_comparison_without_data_still_has_the_all_row() -> None:
    empty = _volume().filter(pl.col("week_start") < date(2000, 1, 1))
    comparison = logic.week_comparison(empty, TODAY)
    assert [row["sport"] for row in comparison] == ["all"]
    assert comparison[0]["this"]["count"] == 0.0


def test_sync_freshness() -> None:
    now = datetime(2026, 12, 17, 12, 0, tzinfo=timezone.utc)
    recent = (now - timedelta(hours=5)).isoformat()
    old = (now - timedelta(hours=40)).isoformat()

    fresh = logic.sync_freshness({"ingestion": {"recorded_at": recent}}, now)
    assert fresh["ingestion_age_h"] == pytest.approx(5.0)
    assert fresh["stale"] is False

    assert logic.sync_freshness({"ingestion": {"recorded_at": old}}, now)["stale"] is True

    failed = logic.sync_freshness(
        {"ingestion": {"recorded_at": recent, "error_message": "GarminAuthError: HTTP 500"}}, now
    )
    assert failed["ingestion_error"] == "GarminAuthError: HTTP 500"
    assert fresh["ingestion_error"] is None

    # No ingestion record yet (before the first run of the new code): not stale, no age.
    unknown = logic.sync_freshness({"ingestion": None, "processing": None}, now)
    assert unknown["ingestion_age_h"] is None
    assert unknown["stale"] is False
