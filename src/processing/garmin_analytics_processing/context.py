"""Inputs shared by every activity: HR zones, HRmax fallback, resting HR by date."""

from __future__ import annotations

import bisect
import statistics
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Any

from .settings import ProcessingSettings

DEFAULT_RESTING_HR = 60.0
DEFAULT_HR_MAX = 190


class RestingHrLookup:
    """Resting HR for a date, falling back to wider medians when the day has none.

    Order: the day's value, median within +/-28 days, median within +/-365 days,
    Garmin's zone setting, median of all values, then a fixed default. The
    source is returned with the value so each activity records what was used.
    """

    def __init__(self, values: Mapping[date, float], zones_resting: float | None = None) -> None:
        self._values = dict(values)
        self._dates = sorted(self._values)
        self._zones_resting = zones_resting

    def _median_within(self, d: date, days: int) -> float | None:
        lo = bisect.bisect_left(self._dates, d - timedelta(days=days))
        hi = bisect.bisect_right(self._dates, d + timedelta(days=days))
        window = [self._values[x] for x in self._dates[lo:hi]]
        return statistics.median(window) if window else None

    def get(self, d: date) -> tuple[float, str]:
        if d in self._values:
            return self._values[d], "day"
        for days, label in ((28, "median_28d"), (365, "median_365d")):
            value = self._median_within(d, days)
            if value is not None:
                return value, label
        if self._zones_resting:
            return float(self._zones_resting), "garmin_zones"
        if self._values:
            return statistics.median(self._values.values()), "median_all"
        return DEFAULT_RESTING_HR, "default"


def zones_resting_hr(zones_response: Any) -> float | None:
    """restingHeartRateUsed from Garmin's DEFAULT zone set, if configured."""
    if not isinstance(zones_response, list):
        return None
    for entry in zones_response:
        if isinstance(entry, dict) and entry.get("sport") == "DEFAULT":
            value = entry.get("restingHeartRateUsed")
            return float(value) if value else None
    return None


@dataclass(frozen=True)
class ActivityContext:
    zones_response: Any
    resting_hr: RestingHrLookup
    fallback_hr_max: int
    trimp_coefficients: tuple[float, float]
    settings: ProcessingSettings = field(default_factory=ProcessingSettings)
    sport_overrides: Mapping[int, str] = field(default_factory=dict)
