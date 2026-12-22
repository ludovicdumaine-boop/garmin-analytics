"""Classify a session as easy, moderate or hard from its time in HR zones.

Default thresholds (adjustable on the dashboard's Settings page):
- hard: at least 15% of HR time in Zones 4-5, or at least 10 minutes in Zone 5
- easy: at least 80% of HR time below Zone 3 (below Zone 1, Zone 1 or Zone 2)
- moderate: everything else
- unknown: no HR time
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

HARD_SHARE_Z45 = 0.15
HARD_MIN_Z5_S = 600.0
EASY_SHARE_BELOW_Z3 = 0.80


@dataclass(frozen=True)
class IntensityThresholds:
    hard_share_z45: float = HARD_SHARE_Z45
    hard_min_z5_s: float = HARD_MIN_Z5_S
    easy_share_below_z3: float = EASY_SHARE_BELOW_Z3


DEFAULT_THRESHOLDS = IntensityThresholds()


def intensity_class(
    zone_seconds: Sequence[float], thresholds: IntensityThresholds = DEFAULT_THRESHOLDS
) -> str:
    """zone_seconds: seconds in zones 0 (below Zone 1) to 5."""
    total = sum(zone_seconds)
    if total <= 0:
        return "unknown"
    z0, z1, z2, _z3, z4, z5 = zone_seconds
    if (z4 + z5) / total >= thresholds.hard_share_z45 or z5 >= thresholds.hard_min_z5_s:
        return "hard"
    if (z0 + z1 + z2) / total >= thresholds.easy_share_below_z3:
        return "easy"
    return "moderate"
