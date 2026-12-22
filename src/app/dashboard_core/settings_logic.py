"""Settings page logic: defaults, validation, zones from a threshold HR, recompute status.

The stored item is read by processing (garmin_analytics_processing.settings);
the keys and units must match: floors in bpm, shares as fractions, minutes in seconds.
"""

from __future__ import annotations

from collections.abc import Mapping
from datetime import datetime
from typing import Any

ZONE_MODE_LABELS = {"garmin": "Garmin's figures (watch zones at the time)",
                    "custom": "My zones, from the heart-rate samples"}
CUSTOM_SPORTS_LABELS = {"foot": "Running and hiking", "all": "All sports"}

# Provisional zones from "easy up to 146 bpm": a lactate threshold of about 164 bpm
# (Friel: zone 2 tops out at 89 % of it). Zone 1 from 100 bpm (below: very light).
DEFAULT_CUSTOM_FLOORS = (100, 140, 147, 155, 164)

DEFAULTS: dict[str, Any] = {
    "zone_mode": "garmin",
    "custom_floors": DEFAULT_CUSTOM_FLOORS,
    "custom_sports": "foot",
    "hr_max": None,
    "hr_rest": None,
    "hard_share_z45": 0.15,
    "hard_min_z5_s": 600.0,
    "easy_share_below_z3": 0.80,
}
COMPARED = tuple(DEFAULTS)


def with_defaults(stored: Mapping[str, Any]) -> dict[str, Any]:
    values = {**DEFAULTS, **{k: v for k, v in stored.items() if k in DEFAULTS and v is not None}}
    values["custom_floors"] = tuple(int(f) for f in values["custom_floors"])
    for key in ("hr_max", "hr_rest"):
        values[key] = None if values[key] is None else int(values[key])
    return values


def floors_from_lthr(lthr: int) -> tuple[int, int, int, int, int]:
    """Friel's running zones from a lactate threshold HR: 2 from 85 %, 3 from 90 %,
    4 from 95 %, 5 from 100 %. Zone 1 starts at 100 bpm."""
    return (100, round(lthr * 0.85), round(lthr * 0.90), round(lthr * 0.95), lthr)


def describe_zones(floors: list[int] | tuple[int, ...]) -> str:
    z1, z2, z3, z4, z5 = floors
    return (f"Zone 1: {z1}–{z2 - 1}, zone 2: {z2}–{z3 - 1}, zone 3: {z3}–{z4 - 1}, "
            f"zone 4: {z4}–{z5 - 1}, zone 5: {z5} bpm and above. Easy means mostly below "
            f"{z3} bpm; hard means a real share at {z4} bpm or more.")


def validate(values: Mapping[str, Any]) -> list[str]:
    problems = []
    floors = list(values["custom_floors"])
    if values["zone_mode"] == "custom" and any(b <= a for a, b in zip(floors, floors[1:])):
        problems.append("Each zone must start higher than the one below it.")
    hr_max, hr_rest = values.get("hr_max"), values.get("hr_rest")
    if hr_max is not None and values["zone_mode"] == "custom" and hr_max <= floors[-1]:
        problems.append("Maximum HR must be above the start of zone 5.")
    if hr_max is not None and hr_rest is not None and hr_max <= hr_rest:
        problems.append("Maximum HR must be above resting HR.")
    return problems


def differs(values: Mapping[str, Any], current: Mapping[str, Any]) -> bool:
    def norm(key: str, value: Any) -> Any:
        if key == "custom_floors":
            return tuple(int(v) for v in value)
        if isinstance(value, float):
            return round(value, 4)
        return value

    return any(norm(k, values.get(k)) != norm(k, current.get(k)) for k in COMPARED)


def recompute_status(saved_at: str | None, processing: Mapping[str, Any] | None,
                     now: datetime) -> str:
    """Plain-English state of the recompute that follows a settings change."""
    if not saved_at:
        return "Default settings; no recompute has been requested from this page."
    saved = datetime.fromisoformat(saved_at)
    last = processing or {}
    recorded = datetime.fromisoformat(last["recorded_at"]) if last.get("recorded_at") else None
    minutes = int((now - saved).total_seconds() // 60)
    if recorded is None or recorded < saved:
        return (f"Settings saved {minutes} min ago. The recompute is running; the first step "
                "reports after up to 15 minutes.")
    remaining = int(last.get("remaining") or 0)
    if remaining > 0:
        return (f"Recompute running: {remaining} activities still to process "
                f"(last step {last.get('processed', 0)} done).")
    return ("Recompute finished. Press 'Refresh data' to see the results everywhere. "
            "The terrain step then redoes its work in the background (about 7 minutes).")
