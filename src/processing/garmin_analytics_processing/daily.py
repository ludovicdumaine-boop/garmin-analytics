"""Flatten raw daily-metric windows into one row per calendar date.

Response shapes come from the stored raw files (inspected December 2026).
Garmin reports "no data" as 0 in some places (for example a resting HR of 0),
so zeros are stored as missing. The 28-day windows never overlap, so each
date gets each metric from exactly one window.

The HRV shape is not yet confirmed: no stored window contains HRV data. The
parser looks for an 'hrvSummaries' list and otherwise stores nothing.
"""

from __future__ import annotations

from collections.abc import Iterable
from datetime import date
from typing import Any

DAILY_COLUMNS = (
    "resting_hr",
    "min_hr",
    "max_hr",
    "steps",
    "calories_total",
    "calories_active",
    "intensity_min_moderate",
    "intensity_min_vigorous",
    "sleep_s",
    "deep_sleep_s",
    "light_sleep_s",
    "rem_sleep_s",
    "hrv_last_night_ms",
    "body_battery_charged",
    "body_battery_drained",
    "vo2max_running",
    "vo2max_cycling",
    "weight_kg",
)


def _positive(value: Any) -> float | None:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if number > 0 else None


def _date(value: Any) -> date | None:
    if not isinstance(value, str):
        return None
    try:
        return date.fromisoformat(value[:10])
    except ValueError:
        return None


def _summaries(data: Any) -> Iterable[tuple[date, dict[str, Any]]]:
    for item in (data or {}).get("data", []) if isinstance(data, dict) else []:
        d = _date(item.get("calendarDate"))
        if d is None:
            continue
        hr = item.get("heartRate") or {}
        calories = item.get("calories") or {}
        minutes = item.get("intensityMinutes") or {}
        steps = ((item.get("movement") or {}).get("steps") or {}).get("value")
        yield d, {
            "resting_hr": _positive(hr.get("restingValue")),
            "min_hr": _positive(hr.get("minValue")),
            "max_hr": _positive(hr.get("maxValue")),
            "steps": _positive(steps),
            "calories_total": _positive(calories.get("burnedTotal")),
            "calories_active": _positive(calories.get("burnedActive")),
            "intensity_min_moderate": _positive(minutes.get("moderate")),
            "intensity_min_vigorous": _positive(minutes.get("vigorous")),
        }


def _sleep(data: Any) -> Iterable[tuple[date, dict[str, Any]]]:
    for item in data if isinstance(data, list) else []:
        d = _date(item.get("calendarDate"))
        if d is None:
            continue
        yield d, {
            "sleep_s": _positive(item.get("sleepTimeSeconds")),
            "deep_sleep_s": _positive(item.get("deepSleepSeconds")),
            "light_sleep_s": _positive(item.get("lightSleepSeconds")),
            "rem_sleep_s": _positive(item.get("remSleepSeconds")),
        }


def _hrv(data: Any) -> Iterable[tuple[date, dict[str, Any]]]:
    items = data.get("hrvSummaries", []) if isinstance(data, dict) else []
    for item in items if isinstance(items, list) else []:
        d = _date(item.get("calendarDate"))
        if d is not None:
            yield d, {"hrv_last_night_ms": _positive(item.get("lastNightAvg"))}


def _body_battery(data: Any) -> Iterable[tuple[date, dict[str, Any]]]:
    for item in data if isinstance(data, list) else []:
        d = _date(item.get("date"))
        if d is not None:
            yield d, {
                "body_battery_charged": _positive(item.get("charged")),
                "body_battery_drained": _positive(item.get("drained")),
            }


def _vo2_max(data: Any) -> Iterable[tuple[date, dict[str, Any]]]:
    for item in data if isinstance(data, list) else []:
        for key, column in (("generic", "vo2max_running"), ("cycling", "vo2max_cycling")):
            entry = item.get(key) or {}
            d = _date(entry.get("calendarDate"))
            if d is not None:
                yield d, {column: _positive(entry.get("vo2MaxPreciseValue"))}


def _weight(data: Any) -> Iterable[tuple[date, dict[str, Any]]]:
    items = data.get("dailyWeightSummaries", []) if isinstance(data, dict) else []
    for item in items:
        d = _date(item.get("summaryDate"))
        grams = _positive((item.get("latestWeight") or {}).get("weight"))
        if d is not None:
            yield d, {"weight_kg": grams / 1000.0 if grams else None}


_PARSERS = {
    "daily_summaries": _summaries,
    "sleep": _sleep,
    "hrv": _hrv,
    "body_battery": _body_battery,
    "vo2_max": _vo2_max,
    "weight": _weight,
}


def flatten_daily(windows: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
    """windows: raw window objects ({"metric", "data", ...}). Returns rows sorted by date.

    Only dates with at least one value are returned.
    """
    rows: dict[date, dict[str, Any]] = {}
    for window in windows:
        parser = _PARSERS.get(window.get("metric", ""))
        if parser is None:
            continue
        for d, values in parser(window.get("data")):
            row = rows.setdefault(d, {"date": d, **{c: None for c in DAILY_COLUMNS}})
            for column, value in values.items():
                if value is not None:
                    row[column] = value
    return [
        row for d, row in sorted(rows.items()) if any(row[c] is not None for c in DAILY_COLUMNS)
    ]
