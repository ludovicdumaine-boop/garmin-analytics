"""Settings and sport corrections in processing."""
from __future__ import annotations

from typing import Any

from garmin_analytics_analytics.intensity import IntensityThresholds, intensity_class
from garmin_analytics_analytics.trimp import MALE
from garmin_analytics_processing.context import ActivityContext, RestingHrLookup
from garmin_analytics_processing.settings import ProcessingSettings, sport_overrides
from garmin_analytics_processing.stage_a import process_activity

from .conftest import GARMIN_ZONES

CUSTOM = ProcessingSettings.from_item({
    "zone_mode": "custom", "custom_floors": [100, 140, 147, 155, 164], "custom_sports": "foot",
})


def _ctx(settings: ProcessingSettings = ProcessingSettings(),
         overrides: dict[int, str] | None = None) -> ActivityContext:
    return ActivityContext(zones_response=GARMIN_ZONES, resting_hr=RestingHrLookup({}),
                           fallback_hr_max=190, trimp_coefficients=MALE, settings=settings,
                           sport_overrides=overrides or {})


class TestFromItem:
    def test_empty_means_defaults(self) -> None:
        settings = ProcessingSettings.from_item(None)
        assert settings.zone_mode == "garmin" and not settings.custom_zones_apply("running")

    def test_custom_zones_apply_to_running_and_hiking_only(self) -> None:
        assert CUSTOM.custom_zones_apply("running") and CUSTOM.custom_zones_apply("hiking")
        assert not CUSTOM.custom_zones_apply("cycling")

    def test_invalid_floors_are_ignored(self) -> None:
        settings = ProcessingSettings.from_item(
            {"zone_mode": "custom", "custom_floors": [100, 150, 140, 160, 170]})
        assert settings.custom_floors is None and not settings.custom_zones_apply("running")

    def test_thresholds_and_numbers_from_dynamodb(self) -> None:
        settings = ProcessingSettings.from_item(
            {"hard_share_z45": 0.25, "hr_max": 190.0, "hr_rest": "", "unknown": 1})
        assert settings.thresholds.hard_share_z45 == 0.25
        assert settings.thresholds.easy_share_below_z3 == 0.80
        assert settings.hr_max == 190.0 and settings.hr_rest is None


def test_thresholds_change_the_class() -> None:
    zones = [0, 0, 600, 1800, 500, 0]  # 17 % in zones 4-5.
    assert intensity_class(zones) == "hard"
    assert intensity_class(zones, IntensityThresholds(hard_share_z45=0.25)) == "moderate"


def test_sport_overrides_from_items() -> None:
    items: list[dict[str, Any]] = [{"sk": "571545512", "sport_group": "cycling"},
                                   {"sk": "42", "exclude_from_records": True}, {"sk": "bad"}]
    assert sport_overrides(items) == {571545512: "cycling"}


class TestStageA:
    def test_custom_zones_use_the_heart_rate_samples(
        self, activity_metadata: dict[str, Any], activity_zip: bytes
    ) -> None:
        result = process_activity(activity_metadata, activity_zip, _ctx(CUSTOM))
        metrics = result.metrics
        assert metrics["zone_source"] == "custom_zones"
        assert sum(metrics[f"hr_zone_s_{i}"] for i in range(6)) > 0

    def test_without_samples_garmin_figures_stay(self, activity_metadata: dict[str, Any]) -> None:
        result = process_activity(activity_metadata, None, _ctx(CUSTOM))
        assert result.metrics["zone_source"] == "garmin_activity"

    def test_hr_settings_are_used_for_trimp(
        self, activity_metadata: dict[str, Any], activity_zip: bytes
    ) -> None:
        settings = ProcessingSettings.from_item({"hr_max": 200, "hr_rest": 45})
        metrics = process_activity(activity_metadata, activity_zip, _ctx(settings)).metrics
        assert metrics["hr_max_used"] == 200.0
        assert (metrics["hr_rest_used"], metrics["hr_rest_source"]) == (45.0, "setting")

    def test_a_sport_correction_wins(
        self, activity_metadata: dict[str, Any], activity_zip: bytes
    ) -> None:
        activity_id = int(activity_metadata["activityId"])
        result = process_activity(activity_metadata, activity_zip, _ctx(overrides={activity_id: "cycling"}))
        assert result.activity["sport_group"] == "cycling"
        assert result.metrics["sport_group"] == "cycling"
        assert result.metrics["best_time_1000m"] is None  # Running distances no longer apply.
