"""Validate an activity summary (metadata.json from Garmin's activity list)."""

from __future__ import annotations

from datetime import date, datetime, timezone
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, model_validator

# Plausibility limits: values outside are cleared, not rejected.
HR_MIN, HR_MAX = 25.0, 250.0
SPEED_MAX_MPS = 30.0


class ActivitySummary(BaseModel):
    """Fields used by processing. Garmin omits empty fields, so most are optional."""

    model_config = ConfigDict(extra="ignore", populate_by_name=True)

    activity_id: int = Field(alias="activityId")
    name: str | None = Field(default=None, alias="activityName")
    activity_type: dict[str, Any] | None = Field(default=None, alias="activityType")
    start_time_gmt: str | None = Field(default=None, alias="startTimeGMT")
    start_time_local: str | None = Field(default=None, alias="startTimeLocal")
    begin_timestamp: int | None = Field(default=None, alias="beginTimestamp")
    duration: float | None = None
    moving_duration: float | None = Field(default=None, alias="movingDuration")
    distance: float | None = None
    elevation_gain: float | None = Field(default=None, alias="elevationGain")
    average_hr: float | None = Field(default=None, alias="averageHR")
    max_hr: float | None = Field(default=None, alias="maxHR")
    calories: float | None = None
    average_speed: float | None = Field(default=None, alias="averageSpeed")
    hr_time_in_zone_1: float | None = Field(default=None, alias="hrTimeInZone_1")
    hr_time_in_zone_2: float | None = Field(default=None, alias="hrTimeInZone_2")
    hr_time_in_zone_3: float | None = Field(default=None, alias="hrTimeInZone_3")
    hr_time_in_zone_4: float | None = Field(default=None, alias="hrTimeInZone_4")
    hr_time_in_zone_5: float | None = Field(default=None, alias="hrTimeInZone_5")

    @model_validator(mode="after")
    def _needs_start_time(self) -> ActivitySummary:
        if self.start_time is None:
            raise ValueError("activity has no usable start time")
        return self

    @property
    def type_key(self) -> str | None:
        return (self.activity_type or {}).get("typeKey")

    @property
    def start_time(self) -> datetime | None:
        """Start in UTC: startTimeGMT, else beginTimestamp (epoch ms)."""
        if self.start_time_gmt:
            try:
                return datetime.fromisoformat(self.start_time_gmt).replace(tzinfo=timezone.utc)
            except ValueError:
                pass
        if self.begin_timestamp:
            return datetime.fromtimestamp(self.begin_timestamp / 1000, tz=timezone.utc)
        return None

    @property
    def start_date_local(self) -> date:
        """The athlete's calendar day, used for daily load and weekly volume."""
        if self.start_time_local:
            try:
                return datetime.fromisoformat(self.start_time_local).date()
            except ValueError:
                pass
        assert self.start_time is not None  # Guaranteed by the validator.
        return self.start_time.date()

    @property
    def garmin_zone_seconds(self) -> list[float] | None:
        """Garmin's own time in Zones 1-5 for this activity, if reported."""
        zones = [
            self.hr_time_in_zone_1,
            self.hr_time_in_zone_2,
            self.hr_time_in_zone_3,
            self.hr_time_in_zone_4,
            self.hr_time_in_zone_5,
        ]
        if all(z is None for z in zones):
            return None
        return [z or 0.0 for z in zones]


def clean_samples(samples: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], int]:
    """Drop samples whose timestamp does not increase; clear implausible values.

    Returns (clean samples, number of values cleared).
    """
    cleaned: list[dict[str, Any]] = []
    cleared = 0
    last_ts: datetime | None = None
    for sample in samples:
        ts = sample["timestamp"]
        if last_ts is not None and ts <= last_ts:
            continue
        last_ts = ts
        s = dict(sample)
        if s["hr"] is not None and not HR_MIN <= s["hr"] <= HR_MAX:
            s["hr"] = None
            cleared += 1
        if s["speed_mps"] is not None and not 0 <= s["speed_mps"] <= SPEED_MAX_MPS:
            s["speed_mps"] = None
            cleared += 1
        if s["lat"] is not None and not -90 <= s["lat"] <= 90:
            s["lat"] = s["lon"] = None
            cleared += 1
        if s["lon"] is not None and not -180 <= s["lon"] <= 180:
            s["lat"] = s["lon"] = None
            cleared += 1
        cleaned.append(s)
    return cleaned, cleared
