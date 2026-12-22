"""Display formatting: metric units, English labels."""

from __future__ import annotations

import math

DASH = "–"

SPORT_LABELS = {
    "all": "All sports",
    "running": "Running",
    "cycling": "Cycling",
    "mountain_biking": "Mountain biking",
    "hiking": "Hiking",
    "other": "Other",
}


def _missing(value: float | None) -> bool:
    return value is None or (isinstance(value, float) and math.isnan(value))


def format_km(metres: float | None) -> str:
    return DASH if _missing(metres) else f"{metres / 1000:.1f} km"  # type: ignore[operator]


def format_duration(seconds: float | None) -> str:
    """'1h 30m' from one hour up, otherwise '52m 52s'."""
    if _missing(seconds):
        return DASH
    total = int(round(seconds))  # type: ignore[arg-type]
    hours, rest = divmod(total, 3600)
    minutes, secs = divmod(rest, 60)
    return f"{hours}h {minutes:02d}m" if hours else f"{minutes}m {secs:02d}s"


def format_pace(speed_mps: float | None) -> str:
    """Pace in min/km from a speed in m/s."""
    if _missing(speed_mps) or speed_mps <= 0:  # type: ignore[operator]
        return DASH
    minutes, secs = divmod(int(round(1000 / speed_mps)), 60)  # type: ignore[operator]
    return f"{minutes}:{secs:02d} /km"


def format_speed(speed_mps: float | None) -> str:
    return DASH if _missing(speed_mps) else f"{speed_mps * 3.6:.1f} km/h"  # type: ignore[operator]


def pct_change(new: float | None, old: float | None) -> float | None:
    """Percentage change from old to new; None when there is no meaningful base."""
    if _missing(new) or _missing(old) or old == 0:
        return None
    return (new - old) / old * 100  # type: ignore[operator]


def format_delta(pct: float | None) -> str | None:
    """'+12%' for st.metric deltas; None hides the delta."""
    return None if pct is None else f"{pct:+.0f}%"


def format_age(hours: float | None) -> str:
    """How long ago something happened."""
    if hours is None:
        return "not recorded yet"
    if hours < 1:
        return f"{max(int(round(hours * 60)), 1)} min ago"
    if hours < 48:
        return f"{hours:.0f} h ago"
    return f"{hours / 24:.0f} days ago"
