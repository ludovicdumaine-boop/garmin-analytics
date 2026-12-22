"""Stage A on the real sample activity."""
from __future__ import annotations

from typing import Any

import pytest

from garmin_analytics_analytics.trimp import MALE
from garmin_analytics_processing.context import ActivityContext, RestingHrLookup
from garmin_analytics_processing.stage_a import process_activity

from .conftest import GARMIN_ZONES


def _ctx() -> ActivityContext:
    return ActivityContext(
        zones_response=GARMIN_ZONES,
        resting_hr=RestingHrLookup({}),
        fallback_hr_max=190,
        trimp_coefficients=MALE,
    )


def test_full_activity(activity_metadata: dict[str, Any], activity_zip: bytes) -> None:
    result = process_activity(activity_metadata, activity_zip, _ctx())
    a, m = result.activity, result.metrics

    assert a["stream_status"] == "ok"
    assert a["sample_count"] == 684 == len(result.samples)
    assert a["sport_group"] == "running"

    # Garmin's own zone figures are used; 47% of the time is in Zone 4.
    assert m["zone_source"] == "garmin_activity"
    assert m["intensity_class"] == "hard"

    assert m["trimp_method"] == "stream"
    assert m["trimp"] > 0
    assert m["hr_max_used"] == 193.0
    assert m["hr_rest_source"] == "default"

    # Garmin reports a fastest 1 km of 297 s for this run; whole-sample
    # windows without interpolation land close to it.
    assert m["best_time_1000m"] == pytest.approx(297, abs=20)
    assert m["best_speed_60s"] > 0
    assert m["best_speed_3600s"] is None  # The run is shorter than an hour.
    assert m["best_time_20000m"] is None  # Cycling distances only for rides.


def test_no_original_file_still_gives_load_from_average_hr(
    activity_metadata: dict[str, Any],
) -> None:
    result = process_activity(activity_metadata, None, _ctx())
    assert result.activity["stream_status"] == "no_file"
    assert result.samples == []
    assert result.metrics["trimp_method"] == "avg_hr"
    assert result.metrics["trimp"] > 0


def test_no_hr_at_all_leaves_trimp_empty() -> None:
    metadata = {"activityId": 5, "beginTimestamp": 1710496800000, "duration": 1800.0,
                "activityType": {"typeKey": "cycling"}}
    result = process_activity(metadata, None, _ctx())
    assert result.metrics["trimp"] is None
    assert result.metrics["trimp_method"] is None
    assert result.metrics["intensity_class"] == "unknown"
