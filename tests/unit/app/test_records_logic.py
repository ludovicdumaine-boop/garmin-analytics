"""Records and activity corrections, on small hand-built tables (needs polars)."""
from __future__ import annotations

from datetime import date, datetime

import pytest

pl = pytest.importorskip("polars")

from dashboard_core import records_logic as logic  # noqa: E402


def activities() -> "pl.DataFrame":
    rows = [
        # id, day, sport, best 1 km (s), best 60 s speed, distance, Garmin gain, terrain gain
        (1, date(2020, 5, 1), "running", 300.0, 3.5, 10000.0, 100.0, 90.0),
        (2, date(2021, 5, 1), "running", 280.0, 3.4, 12000.0, 120.0, None),
        (3, date(2022, 5, 1), "running", 290.0, 3.8, 8000.0, 50.0, 40.0),
        (4, date(2014, 6, 4), "running", 98.0, 11.0, 16000.0, 30.0, 30.0),  # A ride tagged as a run.
        (5, date(2023, 5, 1), "cycling", None, 12.0, 80000.0, 900.0, 600.0),
        (6, date(2000, 1, 1), "running", 200.0, 4.0, 5000.0, 0.0, None),  # Invalid date.
    ]
    frame = pl.DataFrame(rows, orient="row", schema={
        "activity_id": pl.Int64, "start_date_local": pl.Date, "sport_group": pl.String,
        "best_time_1000m": pl.Float64, "best_speed_60s": pl.Float64, "distance_m": pl.Float64,
        "elevation_gain_m": pl.Float64, "terrain_gain_m": pl.Float64})
    return frame.with_columns(
        pl.col("start_date_local").cast(pl.Datetime).alias("start_time"),
        pl.format("Activity {}", pl.col("activity_id")).alias("name"),
    )


RUN_1K = next(r for r in logic.RECORDS["running"] if r.column == "best_time_1000m")
RUN_PACE_1MIN = next(r for r in logic.RECORDS["running"] if r.column == "best_speed_60s")
RIDE_CLIMB = next(r for r in logic.RECORDS["cycling"] if r.column == "gain_m")
RIDE_LONGEST = next(r for r in logic.RECORDS["cycling"] if r.column == "distance_m")


def frame(overrides=()) -> "pl.DataFrame":
    return logic.candidates(logic.apply_overrides(activities(), overrides))


class TestHistory:
    def test_each_improvement_is_listed_with_the_previous_value(self) -> None:
        steps = logic.history(frame(), RUN_1K)
        assert [s["activity_id"] for s in steps] == [1, 2]
        assert steps[1]["previous"] == 300.0 and steps[1]["value"] == 280.0

    def test_implausible_runs_and_invalid_dates_are_left_out(self) -> None:
        records, dropped = logic.current_records(frame(), "running")
        best_1k = next(r for r in records if r["record"] is RUN_1K)
        assert best_1k["activity_id"] == 2  # Not 4 (1:38 /km) or 6 (2000-01-01).
        assert dropped == 2  # Activity 4: its 1 km and its 1-min speed.

    def test_higher_is_better_records(self) -> None:
        steps = logic.history(frame(), RUN_PACE_1MIN)
        assert [s["activity_id"] for s in steps] == [1, 3]


class TestCorrections:
    def test_a_corrected_sport_moves_the_activity(self) -> None:
        fixed = frame([{"activity_id": 4, "sport_group": "cycling", "exclude_from_records": False}])
        _, dropped = logic.current_records(fixed, "running")
        assert dropped == 0
        longest = logic.history(fixed, RIDE_LONGEST)
        assert [s["activity_id"] for s in longest] == [4, 5]
        corrected = logic.apply_overrides(activities(), [{"activity_id": 4, "sport_group": "cycling"}])
        row = corrected.filter(pl.col("activity_id") == 4).row(0, named=True)
        assert row["original_sport_group"] == "running" and row["sport_corrected"] is True

    def test_an_excluded_activity_holds_no_record(self) -> None:
        fixed = frame([{"activity_id": 2, "exclude_from_records": True}])
        steps = logic.history(fixed, RUN_1K)
        # Without activity 2 (4:40), activity 3 (4:50) now beats activity 1 (5:00).
        assert [s["activity_id"] for s in steps] == [1, 3]

    def test_no_overrides_changes_nothing(self) -> None:
        corrected = logic.apply_overrides(activities(), [])
        assert corrected["sport_group"].to_list() == activities()["sport_group"].to_list()
        assert not corrected["exclude_from_records"].any()


def test_elevation_records_prefer_the_terrain_model() -> None:
    steps = logic.history(frame(), RIDE_CLIMB)
    assert steps[-1]["value"] == 600.0  # Terrain, not Garmin's 900.


def test_formatting() -> None:
    assert logic.format_value(RUN_1K, 280.0) == "4:40"
    assert logic.format_value(RUN_PACE_1MIN, 1000 / 240) == "4:00 /km"
    assert logic.format_value(RIDE_LONGEST, 80000.0) == "80.0 km"
    assert logic.format_value(RIDE_CLIMB, 612.4) == "612 m"
    assert logic.format_value(RUN_1K, None) == "–"


def test_sports_with_records() -> None:
    assert logic.sports_with_records(frame()) == ["running", "cycling"]


_ = datetime  # Keeps the import used if the fixture changes to explicit times.
