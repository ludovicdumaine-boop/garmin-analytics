"""Banister training impulse (TRIMP).

Source: Banister, E.W. (1991). Modeling elite athletic performance. In
MacDougall, Wenger & Green (eds.), Physiological Testing of the High-Performance
Athlete, 2nd ed., pp. 403-424. Human Kinetics.

    TRIMP = duration_min x HRr x a x e^(b x HRr)
    HRr   = (HR - HRrest) / (HRmax - HRrest)

with a = 0.64, b = 1.92 for men and a = 0.86, b = 1.67 for women.

The stream form sums the formula over samples, each weighted by the time it
represents. The average form applies it once to the activity's average HR and
duration, which is Banister's original definition; it is used when an activity
has an average HR but no HR stream.
"""

from __future__ import annotations

import math
from collections.abc import Sequence

MALE = (0.64, 1.92)
FEMALE = (0.86, 1.67)


def _weight(hr: float, hr_rest: float, hr_max: float, coefficients: tuple[float, float]) -> float:
    a, b = coefficients
    hrr = (hr - hr_rest) / (hr_max - hr_rest)
    hrr = min(max(hrr, 0.0), 1.0)  # HR below rest adds nothing; above max is capped.
    return hrr * a * math.exp(b * hrr)


def trimp_from_stream(
    hr: Sequence[float | None],
    durations: Sequence[float],
    hr_rest: float,
    hr_max: float,
    coefficients: tuple[float, float] = MALE,
) -> float | None:
    """TRIMP summed over samples. None if no sample has HR, or HRmax <= HRrest."""
    if hr_max <= hr_rest:
        return None
    total = 0.0
    counted = False
    for value, duration in zip(hr, durations, strict=True):
        if value is None or duration <= 0:
            continue
        total += duration / 60.0 * _weight(value, hr_rest, hr_max, coefficients)
        counted = True
    return total if counted else None


def trimp_from_average(
    avg_hr: float | None,
    duration_s: float | None,
    hr_rest: float,
    hr_max: float,
    coefficients: tuple[float, float] = MALE,
) -> float | None:
    """Banister's original TRIMP from average HR and duration."""
    if not avg_hr or not duration_s or duration_s <= 0 or hr_max <= hr_rest:
        return None
    return duration_s / 60.0 * _weight(avg_hr, hr_rest, hr_max, coefficients)
