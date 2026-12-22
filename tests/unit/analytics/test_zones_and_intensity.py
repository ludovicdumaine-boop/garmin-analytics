"""HR zones, time in zones, intensity class, streams helpers, sport groups."""
from __future__ import annotations

import pytest

from garmin_analytics_analytics.intensity import intensity_class
from garmin_analytics_analytics.sports import sport_group
from garmin_analytics_analytics.streams import active_time, sample_durations
from garmin_analytics_analytics.zones import time_in_zones, zones_from_garmin, zones_from_hr_max

# Shape of Garmin's /biometric-service/heartRateZones/v2 response (real values).
GARMIN_ZONES = [
    {"trainingMethod": "HR_MAX", "zone1Floor": 147, "zone2Floor": 161, "zone3Floor": 170,
     "zone4Floor": 176, "zone5Floor": 186, "maxHeartRateUsed": 193, "sport": "DEFAULT"},
    {"trainingMethod": "HR_MAX", "zone1Floor": 147, "zone2Floor": 161, "zone3Floor": 170,
     "zone4Floor": 176, "zone5Floor": 186, "maxHeartRateUsed": 193, "sport": "RUNNING"},
    {"trainingMethod": "HR_MAX", "zone1Floor": 120, "zone2Floor": 135, "zone3Floor": 149,
     "zone4Floor": 164, "zone5Floor": 178, "maxHeartRateUsed": 193, "sport": "CYCLING"},
]


class TestZones:
    def test_running_uses_running_set(self) -> None:
        zones = zones_from_garmin(GARMIN_ZONES, "running")
        assert zones is not None
        assert zones.floors == (147, 161, 170, 176, 186)
        assert zones.hr_max == 193
        assert zones.source == "garmin_zones"

    def test_mountain_biking_uses_cycling_set(self) -> None:
        zones = zones_from_garmin(GARMIN_ZONES, "mountain_biking")
        assert zones is not None and zones.floors[0] == 120

    def test_hiking_falls_back_to_default_set(self) -> None:
        zones = zones_from_garmin(GARMIN_ZONES, "hiking")
        assert zones is not None and zones.floors[0] == 147

    @pytest.mark.parametrize("response", [None, {}, [], [{"sport": "DEFAULT"}]])
    def test_unusable_response_gives_none(self, response: object) -> None:
        assert zones_from_garmin(response, "running") is None

    def test_zone_of(self) -> None:
        zones = zones_from_garmin(GARMIN_ZONES, "running")
        assert zones is not None
        assert [zones.zone_of(hr) for hr in (100, 147, 165, 175, 180, 190)] == [0, 1, 2, 3, 4, 5]

    def test_fallback_percent_of_hr_max(self) -> None:
        zones = zones_from_hr_max(200)
        assert zones.floors == (100, 120, 140, 160, 180)
        assert zones.source == "hrmax_percent"

    def test_time_in_zones(self) -> None:
        zones = zones_from_hr_max(200)
        # Floors 100/120/140/160/180: 90 is below Zone 1, 130 is Zone 2.
        seconds = time_in_zones([90.0, 130.0, None, 185.0], [10.0, 20.0, 30.0, 0.0], zones)
        assert seconds == [10.0, 0.0, 20.0, 0.0, 0.0, 0.0]


class TestIntensity:
    @pytest.mark.parametrize(
        ("zone_seconds", "expected"),
        [
            ([0, 0, 0, 0, 0, 0], "unknown"),
            ([600, 1800, 600, 0, 0, 0], "easy"),  # 100% below Zone 3
            ([0, 0, 0, 2000, 400, 0], "hard"),  # 17% in Zones 4-5
            ([0, 0, 0, 5000, 0, 600], "hard"),  # 10 min in Zone 5
            ([0, 1000, 1000, 2000, 100, 0], "moderate"),
        ],
    )
    def test_classes(self, zone_seconds: list[float], expected: str) -> None:
        assert intensity_class(zone_seconds) == expected


class TestStreams:
    def test_pause_longer_than_30_s_counts_as_zero(self) -> None:
        assert sample_durations([0, 5, 10, 100, 104]) == [5, 5, 0, 4, 0]

    def test_active_time_removes_pauses(self) -> None:
        assert active_time([0, 5, 10, 100, 104]) == [0, 5, 10, 10, 14]


@pytest.mark.parametrize(
    ("type_key", "group"),
    [
        ("running", "running"),
        ("treadmill_running", "running"),
        ("cycling", "cycling"),
        ("mountain_biking", "mountain_biking"),
        ("hiking", "hiking"),
        ("swimming", "other"),
        (None, "other"),
    ],
)
def test_sport_group(type_key: str | None, group: str) -> None:
    assert sport_group(type_key) == group
