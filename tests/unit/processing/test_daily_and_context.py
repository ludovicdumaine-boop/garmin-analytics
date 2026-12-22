"""Daily metrics flattening (real response shapes) and the resting-HR fallbacks."""
from __future__ import annotations

from datetime import date

from garmin_analytics_processing.context import RestingHrLookup, zones_resting_hr
from garmin_analytics_processing.daily import flatten_daily


def _windows() -> list[dict]:
    return [
        {"metric": "daily_summaries", "data": {"data": [
            {"calendarDate": "2026-11-02", "heartRate": {"minValue": 48, "maxValue": 160,
             "restingValue": 52}, "movement": {"steps": {"goal": 0, "value": 8000}},
             "calories": {"burnedTotal": 2254, "burnedActive": 301},
             "intensityMinutes": {"moderate": 69, "vigorous": 0}},
            # Garmin reports "no data" as zeros.
            {"calendarDate": "2026-11-03", "heartRate": {"minValue": 0, "maxValue": 0,
             "restingValue": 0}, "movement": {"steps": {"goal": 0, "value": 0}}},
        ]}},
        {"metric": "vo2_max", "data": [
            {"generic": {"calendarDate": "2026-11-02", "vo2MaxPreciseValue": 43.0}, "cycling": None},
        ]},
        {"metric": "weight", "data": {"dailyWeightSummaries": [
            {"summaryDate": "2026-11-02", "latestWeight": {"weight": 74600.0}},
        ]}},
        {"metric": "sleep", "data": [
            {"calendarDate": "2026-11-02", "sleepTimeSeconds": 27000, "deepSleepSeconds": None},
        ]},
        {"metric": "hrv", "data": {}},
        {"metric": "body_battery", "data": [{"date": "2026-11-02", "charged": None}]},
    ]


def test_flatten_daily() -> None:
    rows = flatten_daily(_windows())
    assert [r["date"] for r in rows] == [date(2026, 11, 2)]  # Nov 3 has no real value.
    row = rows[0]
    assert row["resting_hr"] == 52
    assert row["steps"] == 8000
    assert row["vo2max_running"] == 43.0
    assert row["weight_kg"] == 74.6
    assert row["sleep_s"] == 27000
    assert row["deep_sleep_s"] is None
    assert row["intensity_min_vigorous"] is None  # 0 stored as missing


def test_resting_hr_fallback_order() -> None:
    lookup = RestingHrLookup({date(2026, 1, 1): 50.0, date(2026, 1, 20): 54.0})
    assert lookup.get(date(2026, 1, 1)) == (50.0, "day")
    assert lookup.get(date(2026, 1, 10)) == (52.0, "median_28d")
    assert lookup.get(date(2026, 8, 1)) == (52.0, "median_365d")
    assert lookup.get(date(2030, 1, 1)) == (52.0, "median_all")


def test_resting_hr_uses_garmin_zone_setting_before_global_median() -> None:
    lookup = RestingHrLookup({date(2020, 1, 1): 50.0}, zones_resting=58.0)
    assert lookup.get(date(2026, 1, 1)) == (58.0, "garmin_zones")


def test_resting_hr_default_without_any_data() -> None:
    assert RestingHrLookup({}).get(date(2026, 1, 1)) == (60.0, "default")


def test_zones_resting_hr() -> None:
    assert zones_resting_hr([{"sport": "DEFAULT", "restingHeartRateUsed": 55}]) == 55.0
    assert zones_resting_hr([{"sport": "DEFAULT", "restingHeartRateUsed": None}]) is None
    assert zones_resting_hr(None) is None
