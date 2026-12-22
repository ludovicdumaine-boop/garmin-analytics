"""Stage C aggregates."""
from __future__ import annotations

from datetime import date

from garmin_analytics_processing.stage_c import join_metrics, training_load_rows, volume_rows


def _activities() -> list[dict]:
    return [
        {"activity_id": 1, "start_date_local": date(2026, 3, 16), "sport_group": "running",
         "distance_m": 10000.0, "duration_s": 3000.0, "elevation_gain_m": 50.0,
         "calories": 600.0, "deleted": False},
        {"activity_id": 2, "start_date_local": date(2026, 3, 17), "sport_group": "cycling",
         "distance_m": 40000.0, "duration_s": 5400.0, "elevation_gain_m": 300.0,
         "calories": 900.0, "deleted": False},
        {"activity_id": 3, "start_date_local": date(2026, 3, 17), "sport_group": "running",
         "distance_m": 5000.0, "duration_s": 1500.0, "elevation_gain_m": 10.0,
         "calories": 300.0, "deleted": True},
    ]


def _metrics() -> list[dict]:
    return [{"activity_id": 1, "trimp": 80.0}, {"activity_id": 2, "trimp": None},
            {"activity_id": 3, "trimp": 40.0}]


def test_activities_dated_before_2006_are_left_out_of_aggregates() -> None:
    # A watch with an unset clock recorded this one as 2000-01-01.
    bad = {"activity_id": 9, "start_date_local": date(2000, 1, 1), "sport_group": "other",
           "distance_m": 4429.0, "duration_s": 3850.0, "elevation_gain_m": None,
           "calories": None, "deleted": False}
    joined = join_metrics([*_activities(), bad], [*_metrics(), {"activity_id": 9, "trimp": 50.0}])
    assert 9 not in [a["activity_id"] for a in joined]
    rows = training_load_rows(joined, today=date(2026, 3, 20))
    assert min(r["date"] for r in rows) == date(2026, 3, 16)
    assert "other" not in {r["sport_group"] for r in rows}


def test_deleted_activities_are_excluded() -> None:
    joined = join_metrics(_activities(), _metrics())
    assert [a["activity_id"] for a in joined] == [1, 2]
    assert joined[0]["trimp"] == 80.0


def test_training_load_rows_per_group_until_today() -> None:
    joined = join_metrics(_activities(), _metrics())
    rows = training_load_rows(joined, today=date(2026, 3, 20))
    groups = {r["sport_group"] for r in rows}
    assert groups == {"running", "cycling", "all"}
    running = [r for r in rows if r["sport_group"] == "running"]
    assert running[0]["date"] == date(2026, 3, 16)
    assert running[-1]["date"] == date(2026, 3, 20)
    assert running[0]["daily_trimp"] == 80.0
    all_17 = next(r for r in rows if r["sport_group"] == "all" and r["date"] == date(2026, 3, 17))
    assert all_17["activities"] == 1
    assert all_17["activities_with_trimp"] == 0  # The ride has no HR.


def test_volume_rows() -> None:
    rows = volume_rows(join_metrics(_activities(), _metrics()))
    total = next(r for r in rows if r["sport_group"] == "all")
    assert total["count"] == 2 and total["count_with_trimp"] == 1
