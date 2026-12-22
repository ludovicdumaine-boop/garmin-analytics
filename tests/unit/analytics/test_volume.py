"""Weekly volume per sport group."""
from __future__ import annotations

from datetime import date

from garmin_analytics_analytics.volume import week_start, weekly_volume


def test_week_starts_on_monday() -> None:
    assert week_start(date(2026, 3, 20)) == date(2026, 3, 16)  # Friday -> Monday


def test_groups_and_combined_total() -> None:
    activities = [
        {"start_date_local": date(2026, 3, 16), "sport_group": "running", "distance_m": 10000.0,
         "duration_s": 3000.0, "trimp": 80.0},
        {"start_date_local": date(2026, 3, 18), "sport_group": "cycling", "distance_m": 40000.0,
         "duration_s": 5400.0, "trimp": None},
    ]
    rows = {r["sport_group"]: r for r in weekly_volume(activities)}
    assert rows["running"]["distance_m"] == 10000.0
    assert rows["all"]["distance_m"] == 50000.0
    assert rows["all"]["count"] == 2
    assert rows["all"]["count_with_trimp"] == 1
    assert rows["all"]["trimp"] == 80.0
    assert rows["all"]["iso_week"] == "2026-W12"
