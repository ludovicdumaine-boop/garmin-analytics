"""Activity summary validation and stream cleaning."""
from __future__ import annotations

from datetime import date, datetime, timezone
from typing import Any

import pytest
from pydantic import ValidationError

from garmin_analytics_processing.summary import ActivitySummary, clean_samples


def test_real_metadata(activity_metadata: dict[str, Any]) -> None:
    summary = ActivitySummary.model_validate(activity_metadata)
    assert summary.activity_id == 22239999488
    assert summary.type_key == "running"
    assert summary.start_time == datetime(2026, 3, 20, 16, 20, 36, tzinfo=timezone.utc)
    assert summary.start_date_local == date(2026, 3, 20)
    zones = summary.garmin_zone_seconds
    assert zones is not None and zones[3] == pytest.approx(1501.338)


def test_begin_timestamp_is_used_without_gmt_start() -> None:
    summary = ActivitySummary.model_validate({"activityId": 1, "beginTimestamp": 1710496800000})
    assert summary.start_time == datetime(2024, 3, 15, 10, 0, tzinfo=timezone.utc)


def test_missing_start_time_is_rejected() -> None:
    with pytest.raises(ValidationError):
        ActivitySummary.model_validate({"activityId": 1})


def test_no_zone_figures_gives_none() -> None:
    summary = ActivitySummary.model_validate({"activityId": 1, "beginTimestamp": 1})
    assert summary.garmin_zone_seconds is None


def _sample(second: int, **values: Any) -> dict[str, Any]:
    base = {"timestamp": datetime(2026, 1, 1, 0, 0, second, tzinfo=timezone.utc), "lat": 47.0,
            "lon": 7.0, "hr": 140.0, "speed_mps": 3.0, "altitude_m": None, "distance_m": None,
            "cadence": None, "power_w": None, "temperature_c": None}
    return {**base, **values}


def test_clean_samples_drops_repeated_timestamps_and_clears_bad_values() -> None:
    samples = [_sample(0), _sample(0), _sample(5, hr=300.0), _sample(10, speed_mps=50.0)]
    cleaned, cleared = clean_samples(samples)
    assert len(cleaned) == 3
    assert cleaned[1]["hr"] is None
    assert cleaned[2]["speed_mps"] is None
    assert cleared == 2
