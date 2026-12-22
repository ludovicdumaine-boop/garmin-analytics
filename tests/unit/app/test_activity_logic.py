"""Activities page logic: filters, splits, downsampling, zones, best efforts."""
from __future__ import annotations

from datetime import date

import pytest

pl = pytest.importorskip("polars")

from dashboard_core import activity_logic as logic  # noqa: E402


def _activities() -> "pl.DataFrame":
    return pl.DataFrame(
        {
            "activity_id": [1, 2, 3],
            "name": ["Morning Run", "Hill ride", None],
            "sport_group": ["running", "cycling", "hiking"],
            "start_time": [None, None, None],
            "start_date_local": [date(2026, 1, 5), date(2026, 2, 10), date(2026, 3, 15)],
            "distance_m": [10000.0, 40000.0, None],
            "duration_s": [3000.0, 5400.0, 7200.0],
            "intensity_class": ["hard", "easy", "unknown"],
        },
        schema_overrides={"start_time": pl.Datetime},
    )


class TestFilters:
    def test_no_filters_returns_everything_newest_first(self) -> None:
        result = logic.filter_activities(_activities())
        assert sorted(result["activity_id"].to_list()) == [1, 2, 3]

    def test_sport_and_distance(self) -> None:
        result = logic.filter_activities(_activities(), sports=["running", "cycling"], min_km=20)
        assert result["activity_id"].to_list() == [2]

    def test_date_range_is_inclusive(self) -> None:
        result = logic.filter_activities(
            _activities(), date_from=date(2026, 2, 10), date_to=date(2026, 3, 15)
        )
        assert sorted(result["activity_id"].to_list()) == [2, 3]

    def test_name_search_ignores_case_and_handles_missing_names(self) -> None:
        result = logic.filter_activities(_activities(), name_query="RUN")
        assert result["activity_id"].to_list() == [1]

    def test_intensity_and_duration(self) -> None:
        result = logic.filter_activities(_activities(), intensities=["easy", "unknown"],
                                         min_minutes=100)
        assert result["activity_id"].to_list() == [3]


def test_list_table_keeps_numbers_numeric() -> None:
    frame = _activities().with_columns(
        pl.lit(None, dtype=pl.Float64).alias(c)
        for c in ("elevation_gain_m", "avg_hr", "trimp")
    ).with_columns(pl.lit("ok").alias("stream_status"))
    table = logic.list_table(frame)
    assert table["Distance (km)"].to_list()[:2] == [10.0, 40.0]
    assert table["Sport"].to_list() == ["Running", "Cycling", "Hiking"]


def _stream(speed_mps: float = 4.0, seconds: int = 2600, pause: tuple[int, int] | None = None):
    """One sample per second at a constant speed, optionally with a pause that has no samples."""
    times, dists, hrs = [], [], []
    distance = 0.0
    for t in range(seconds + 1):
        paused = pause is not None and pause[0] <= t <= pause[1]
        if pause is not None and pause[0] <= t < pause[1]:
            continue  # The watch recorded nothing during the pause.
        if t > 0 and not paused:
            distance += speed_mps
        times.append(float(t))
        dists.append(distance)
        hrs.append(140.0 + (t // 1000) * 10)
    return pl.DataFrame({"t_offset_s": times, "distance_m": dists, "hr": hrs})


class TestKmSplits:
    def test_constant_speed_gives_equal_splits(self) -> None:
        splits = logic.km_splits(_stream(speed_mps=4.0, seconds=2600))
        # 2600 s at 4 m/s is 10.4 km.
        assert [s["split"] for s in splits][:10] == list(range(1, 11))
        assert all(s["seconds"] == pytest.approx(250.0, abs=0.01) for s in splits[:10])
        assert splits[0]["speed_mps"] == pytest.approx(4.0, abs=0.01)

    def test_last_partial_kilometre_is_kept_when_long_enough(self) -> None:
        splits = logic.km_splits(_stream(speed_mps=4.0, seconds=2600))
        assert splits[-1]["distance_m"] == pytest.approx(400.0, abs=5.0)

    def test_a_short_remainder_is_dropped(self) -> None:
        splits = logic.km_splits(_stream(speed_mps=4.0, seconds=2520))  # 10.08 km
        assert len(splits) == 10

    def test_a_long_pause_does_not_slow_the_split(self) -> None:
        with_pause = logic.km_splits(_stream(pause=(300, 900)))
        assert with_pause[1]["seconds"] == pytest.approx(250.0, abs=0.01)

    def test_average_hr_per_split(self) -> None:
        splits = logic.km_splits(_stream())
        assert splits[0]["avg_hr"] == pytest.approx(140.0, abs=0.5)

    def test_no_distance_means_no_splits(self) -> None:
        assert logic.km_splits(pl.DataFrame({"t_offset_s": [0.0, 1.0]})) == []


class TestSampling:
    def test_few_samples_are_all_kept(self) -> None:
        assert logic.sample_indices([1.0, 2.0, 3.0], max_points=10) == [0, 1, 2]

    def test_a_single_spike_survives_thinning(self) -> None:
        values: list[float | None] = [100.0] * 10_000
        values[4_321] = 190.0
        kept = logic.sample_indices(values, max_points=300)
        assert 4_321 in kept
        assert len(kept) <= 301 * 3

    def test_missing_values_do_not_break_it(self) -> None:
        values: list[float | None] = [None] * 5_000
        assert isinstance(logic.sample_indices(values, max_points=300), list)

    def test_evenly_spaced_includes_both_ends(self) -> None:
        kept = logic.evenly_spaced_indices(10_000, 100)
        assert kept[0] == 0 and kept[-1] == 9_999 and len(kept) <= 100


class TestSmoothing:
    def test_moving_average_ignores_missing(self) -> None:
        assert logic.smooth([2.0, None, 4.0], window=2) == [2.0, None, 3.0]

    def test_pace_is_minutes_per_km(self) -> None:
        assert logic.pace_minutes(1000 / 300) == pytest.approx(5.0)

    def test_standing_still_has_no_pace(self) -> None:
        assert logic.pace_minutes(0.3) is None and logic.pace_minutes(None) is None


class TestZonesAndEfforts:
    def test_zone_rows_from_garmin(self) -> None:
        row = {f"hr_zone_s_{i}": float(i * 60) for i in range(6)} | {"zone_source": "garmin_activity"}
        rows, note = logic.zone_rows(row)
        assert [r["zone"] for r in rows][:2] == ["Below zone 1", "Zone 1"]
        assert sum(r["share"] for r in rows) == pytest.approx(1.0)
        assert "Garmin's own" in note

    def test_no_zone_data_gives_nothing(self) -> None:
        assert logic.zone_rows({"zone_source": None}) == ([], None)

    def test_best_efforts_are_labelled_and_formatted(self) -> None:
        row = {"sport_group": "running", "best_time_1000m": 245.0, "best_time_5000m": 1325.0,
               "best_speed_60s": 4.0, "best_speed_1200s": None, "best_time_10000m": None}
        rows = logic.best_efforts(row)
        assert {"Effort": "Fastest 1.0 km", "Result": "4:05"} in rows
        assert {"Effort": "Fastest 5.0 km", "Result": "22:05"} in rows
        assert {"Effort": "Best over 1 min", "Result": "4:10 /km"} in rows
        assert len(rows) == 3

    def test_cycling_speed_is_shown_in_kmh(self) -> None:
        rows = logic.best_efforts({"sport_group": "cycling", "best_speed_300s": 10.0})
        assert rows == [{"Effort": "Best over 5 min", "Result": "36.0 km/h"}]

    def test_clock_formats(self) -> None:
        assert logic.format_clock(3725) == "1:02:05"
        assert logic.format_clock(None) == "–"


class TestRoute:
    def test_route_skips_samples_without_gps(self) -> None:
        stream = pl.DataFrame({"lat": [1.0, None, 3.0], "lon": [4.0, 5.0, 6.0]})
        assert logic.route_points(stream) == ([1.0, 3.0], [4.0, 6.0])

    def test_no_gps_columns(self) -> None:
        assert logic.route_points(pl.DataFrame({"hr": [1.0]})) == ([], [])
