"""Weekly training volume per sport group (ISO weeks starting Monday)."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable, Mapping
from datetime import date, timedelta
from typing import Any

from .sports import ALL

_SUMS = ("distance_m", "duration_s", "elevation_gain_m", "calories")


def week_start(d: date) -> date:
    """Monday of d's ISO week."""
    return d - timedelta(days=d.weekday())


def weekly_volume(activities: Iterable[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """Aggregate activities into one row per (week, sport group), plus group 'all'.

    Each activity needs: start_date_local (date), sport_group, and optionally
    distance_m, duration_s, elevation_gain_m, calories, trimp. Missing values
    count as 0, except TRIMP: count_with_trimp reports how many activities had one.
    """
    buckets: dict[tuple[date, str], dict[str, Any]] = defaultdict(
        lambda: {**{k: 0.0 for k in _SUMS}, "count": 0, "count_with_trimp": 0, "trimp": 0.0}
    )
    for activity in activities:
        week = week_start(activity["start_date_local"])
        for group in (activity["sport_group"], ALL):
            bucket = buckets[(week, group)]
            bucket["count"] += 1
            for key in _SUMS:
                bucket[key] += activity.get(key) or 0.0
            if activity.get("trimp") is not None:
                bucket["count_with_trimp"] += 1
                bucket["trimp"] += activity["trimp"]
    rows = []
    for (week, group), bucket in sorted(buckets.items()):
        iso = week.isocalendar()
        rows.append(
            {"week_start": week, "iso_week": f"{iso.year}-W{iso.week:02d}", "sport_group": group,
             **bucket}
        )
    return rows
