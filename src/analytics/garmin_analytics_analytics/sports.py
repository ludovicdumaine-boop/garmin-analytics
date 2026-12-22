"""Map Garmin activity type keys onto the platform's sport groups."""

from __future__ import annotations

ALL = "all"
OTHER = "other"

_GROUPS: dict[str, frozenset[str]] = {
    "running": frozenset(
        {
            "running",
            "trail_running",
            "treadmill_running",
            "track_running",
            "street_running",
            "indoor_running",
            "virtual_run",
            "ultra_run",
            "obstacle_run",
        }
    ),
    "cycling": frozenset(
        {
            "cycling",
            "road_biking",
            "indoor_cycling",
            "virtual_ride",
            "gravel_cycling",
            "track_cycling",
            "recumbent_cycling",
            "cyclocross",
            "e_bike_fitness",
        }
    ),
    "mountain_biking": frozenset({"mountain_biking", "e_bike_mountain", "downhill_biking"}),
    "hiking": frozenset({"hiking", "mountaineering"}),
}

_LOOKUP = {type_key: group for group, keys in _GROUPS.items() for type_key in keys}

SPORT_GROUPS: tuple[str, ...] = (*_GROUPS, OTHER)


def sport_group(type_key: str | None) -> str:
    """Return the sport group for a Garmin activityType.typeKey ('other' if unknown)."""
    if not type_key:
        return OTHER
    return _LOOKUP.get(type_key.lower(), OTHER)
