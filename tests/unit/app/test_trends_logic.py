"""Trends page logic, on small hand-built tables (needs polars)."""
from __future__ import annotations

from datetime import date

import pytest

pl = pytest.importorskip("polars")

from dashboard_core import trends_logic as logic  # noqa: E402


def activities() -> "pl.DataFrame":
    rows = [
        # id, day, sport, metres, seconds, gain, terrain gain, intensity, trimp, avg_hr, speed
        (1, date(2026, 1, 5), "running", 10000.0, 3000.0, 100.0, 80.0, "easy", 50.0, 140.0, 3.3),
        (2, date(2026, 1, 7), "running", 5000.0, 1500.0, 50.0, None, "hard", 60.0, 165.0, 3.4),
        (3, date(2026, 2, 3), "cycling", 40000.0, 5400.0, 400.0, 300.0, "unknown", None, None, 7.4),
        (4, date(2026, 2, 10), "hiking", 12000.0, 14400.0, 800.0, 750.0, "moderate", 90.0, 120.0, 0.8),
        (5, date(2000, 1, 1), "running", 1000.0, 300.0, 0.0, None, "easy", 5.0, 130.0, 3.3),
    ]
    frame = pl.DataFrame(
        rows, orient="row",
        schema={"activity_id": pl.Int64, "start_date_local": pl.Date, "sport_group": pl.String,
                "distance_m": pl.Float64, "duration_s": pl.Float64, "elevation_gain_m": pl.Float64,
                "terrain_gain_m": pl.Float64, "intensity_class": pl.String, "trimp": pl.Float64,
                "avg_hr": pl.Float64, "avg_speed_mps": pl.Float64},
    )
    return frame.with_columns(
        pl.when(pl.col("terrain_gain_m").is_not_null()).then(pl.lit("ok")).otherwise(
            pl.lit("no_gps")).alias("terrain_status"),
        (pl.col("duration_s") * 0.8).alias("moving_s"),
        *(pl.lit(600.0).alias(f"hr_zone_s_{i}") for i in range(6)),
        pl.lit(None, dtype=pl.Float64).alias("best_time_1000m"),
        pl.lit(None, dtype=pl.Float64).alias("best_speed_60s"),
    )


def usable() -> "pl.DataFrame":
    return logic.usable(activities())


def test_invalid_dates_are_left_out() -> None:
    assert 5 not in usable()["activity_id"].to_list()


def test_window_bounds() -> None:
    today = date(2026, 12, 21)
    assert logic.window_bounds("4 weeks", today, date(2010, 1, 1)) == (date(2026, 11, 24), today)
    assert logic.window_bounds("All time", today, date(2010, 1, 1)) == (date(2010, 1, 1), today)
    assert logic.window_bounds("12 months", today, date(2026, 6, 1))[0] == date(2026, 6, 1)


def test_select_by_sport_and_dates() -> None:
    frame = logic.select(usable(), "running", date(2026, 1, 1), date(2026, 1, 6))
    assert frame["activity_id"].to_list() == [1]


class TestVolume:
    def test_monthly_totals_per_sport(self) -> None:
        volume = logic.volume(usable(), "Month", "Garmin")
        january = volume.filter(pl.col("period") == date(2026, 1, 1))
        assert january["distance_km"].to_list() == [15.0]
        assert january["count"].to_list() == [2]
        assert january["elevation_m"].to_list() == [150.0]

    def test_terrain_source_falls_back_to_garmin_without_gps(self) -> None:
        volume = logic.volume(usable(), "Month", "Terrain model")
        january = volume.filter(pl.col("period") == date(2026, 1, 1))
        assert january["elevation_m"].to_list() == [130.0]  # 80 (terrain) + 50 (Garmin)

    def test_weeks_start_on_monday(self) -> None:
        volume = logic.volume(usable(), "Week", "Garmin")
        assert date(2026, 1, 5) in volume["period"].to_list()  # 5 Jan 2026 is a Monday.

    def test_period_totals_and_change(self) -> None:
        totals = logic.period_totals(logic.volume(usable(), "Month", "Garmin"))
        assert totals["distance_km"].to_list() == [15.0, 52.0]
        assert totals["distance_km_change_pct"].to_list()[1] == pytest.approx((52 / 15 - 1) * 100)

    def test_rolling_distance(self) -> None:
        rolling = logic.rolling_volume(usable(), date(2026, 1, 5), date(2026, 1, 14))
        by_day = dict(zip(rolling["date"].to_list(), rolling["km_7d"].to_list(), strict=True))
        assert by_day[date(2026, 1, 7)] == pytest.approx(15.0)
        assert by_day[date(2026, 1, 12)] == pytest.approx(5.0)  # Only the 7 Jan run is within 7 days.
        assert by_day[date(2026, 1, 14)] == pytest.approx(0.0)
        assert rolling["km_28d"].to_list()[-1] == pytest.approx(15.0)

    def test_year_over_year(self) -> None:
        yoy = logic.year_over_year(usable())
        assert yoy.filter(pl.col("month") == 2)["distance_km"].to_list() == [52.0]


class TestIntensityAndHeartRate:
    def test_coverage_counts_activities_with_hr(self) -> None:
        assert logic.hr_coverage(usable()) == (3, 4)

    def test_intensity_shares_ignore_unknown(self) -> None:
        shares = logic.intensity_shares(usable(), "Month")
        january = shares.filter(pl.col("period") == date(2026, 1, 1))
        assert sorted(january["share"].to_list()) == [0.5, 0.5]

    def test_zone_hours(self) -> None:
        zones = logic.zone_hours(usable(), "Month")
        january = zones.filter((pl.col("period") == date(2026, 1, 1)) & (pl.col("zone") == "Zone 2"))
        assert january["hours"].to_list() == [pytest.approx(1200 / 3600)]

    def test_resting_hr_rolling_mean(self) -> None:
        daily = pl.DataFrame({"date": [date(2026, 1, d) for d in (1, 2, 3, 10)],
                              "resting_hr": [50.0, 52.0, None, 60.0]})
        frame = logic.resting_hr(daily, date(2026, 1, 1), date(2026, 1, 31))
        assert frame["date"].to_list() == [date(2026, 1, 1), date(2026, 1, 2), date(2026, 1, 10)]
        assert frame["rolling_7d"].to_list() == [50.0, 51.0, 60.0]

    def test_trimp_coverage(self) -> None:
        coverage = logic.trimp_coverage(usable(), "Month")
        assert coverage["share"].to_list() == [1.0, 0.5]


class TestPaceAndSpeed:
    def test_best_paces_drop_implausible_runs(self) -> None:
        frame = usable().with_columns(
            pl.when(pl.col("activity_id") == 1).then(240.0)  # 4:00 /km
            .when(pl.col("activity_id") == 2).then(100.0)  # 1:40 /km: a ride
            .otherwise(None).alias("best_time_1000m")
        )
        paces, dropped = logic.running_best_paces(frame, "Month")
        assert dropped == 1
        assert paces["pace_min_km"].to_list() == [pytest.approx(4.0)]

    def test_ride_speed_in_kmh(self) -> None:
        speed = logic.average_speed(usable(), "Month")
        assert speed["speed_kmh"].to_list() == [pytest.approx(7.4 * 3.6)]

    def test_hiking_moving_pace_is_faster_than_elapsed(self) -> None:
        hiking = logic.hiking_paces(usable(), "Month")
        assert hiking["moving"][0] == pytest.approx(16.0)  # 11,520 s over 12 km
        assert hiking["elapsed"][0] == pytest.approx(20.0)

    def test_best_speed_curve(self) -> None:
        frame = usable().with_columns(pl.lit(4.0).alias("best_speed_60s"))
        curve = logic.best_speed_curve(frame)
        assert curve.filter(pl.col("seconds") == 60)["speed_mps"].to_list() == [4.0]


def test_elevation_both_sources() -> None:
    both = logic.elevation_both(usable(), "Month")
    february = both.filter(pl.col("period") == date(2026, 2, 1)).row(0, named=True)
    assert february["garmin_m"] == 1200.0 and february["terrain_m"] == 1050.0
    assert february["terrain_m_per_km"] == pytest.approx(1050 / 52)
    assert logic.terrain_coverage(usable()) == (3, 4)


def test_vo2max_keeps_days_with_a_value() -> None:
    daily = pl.DataFrame({"date": [date(2026, 1, 1), date(2026, 1, 2)],
                          "vo2max_running": [50.0, None], "vo2max_cycling": [None, None]})
    assert logic.vo2max(daily, date(2026, 1, 1), date(2026, 1, 31)).height == 1
