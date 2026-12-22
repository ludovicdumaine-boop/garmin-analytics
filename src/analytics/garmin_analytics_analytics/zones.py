"""Heart-rate zones.

Zone index 0 means below Zone 1. Zones 1-5 start at their floor (inclusive).
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

# Fallback zone floors as a share of HRmax (Zone 1 starts at 50%).
_FALLBACK_SHARES = (0.50, 0.60, 0.70, 0.80, 0.90)

# Garmin's per-sport zone sets; anything else uses DEFAULT.
_GARMIN_SPORT = {"running": "RUNNING", "cycling": "CYCLING", "mountain_biking": "CYCLING"}


@dataclass(frozen=True)
class HrZones:
    """Zone floors (bpm) for Zones 1-5, plus the HRmax they are based on."""

    floors: tuple[int, int, int, int, int]
    hr_max: int
    source: str  # "garmin_zones" or "hrmax_percent"

    def zone_of(self, hr: float) -> int:
        """Return 0 (below Zone 1) to 5."""
        zone = 0
        for index, floor in enumerate(self.floors, start=1):
            if hr >= floor:
                zone = index
        return zone


def zones_from_garmin(response: Any, sport_group: str) -> HrZones | None:
    """Build zones from Garmin's /biometric-service/heartRateZones/v2 response.

    The response is a list of zone sets, one per sport ("DEFAULT", "RUNNING",
    "CYCLING", ...). Returns None if no usable set is found.
    """
    if not isinstance(response, list):
        return None
    by_sport = {entry.get("sport"): entry for entry in response if isinstance(entry, dict)}
    wanted = _GARMIN_SPORT.get(sport_group, "DEFAULT")
    entry = by_sport.get(wanted) or by_sport.get("DEFAULT")
    if not entry:
        return None
    try:
        floors = tuple(int(entry[f"zone{i}Floor"]) for i in range(1, 6))
        hr_max = int(entry["maxHeartRateUsed"])
    except (KeyError, TypeError, ValueError):
        return None
    if any(b <= a for a, b in zip(floors, floors[1:], strict=False)) or hr_max <= floors[-1]:
        return None
    return HrZones(floors=floors, hr_max=hr_max, source="garmin_zones")  # type: ignore[arg-type]


def zones_from_hr_max(hr_max: int) -> HrZones:
    """Fallback zones as fixed shares of HRmax."""
    floors = tuple(round(hr_max * share) for share in _FALLBACK_SHARES)
    return HrZones(floors=floors, hr_max=hr_max, source="hrmax_percent")  # type: ignore[arg-type]


def time_in_zones(
    hr: Sequence[float | None], durations: Sequence[float], zones: HrZones
) -> list[float]:
    """Seconds spent in each zone, index 0 (below Zone 1) to 5.

    Each sample counts for the duration it represents (see streams.sample_durations).
    """
    seconds = [0.0] * 6
    for value, duration in zip(hr, durations, strict=True):
        if value is None or duration <= 0:
            continue
        seconds[zones.zone_of(value)] += duration
    return seconds
