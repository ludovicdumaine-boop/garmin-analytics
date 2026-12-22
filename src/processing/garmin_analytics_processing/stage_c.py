"""Stage C: aggregate tables, recomputed in full from per-activity rows (plain Python)."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable, Mapping
from datetime import date
from typing import Any

from garmin_analytics_analytics.load import training_load
from garmin_analytics_analytics.sports import ALL
from garmin_analytics_analytics.volume import weekly_volume


# Activities dated before this are treated as having an invalid date (a watch
# with an unset clock records 2000-01-01). They stay in `activities` but are
# left out of the weekly volume and training-load tables.
MIN_VALID_DATE = date(2006, 1, 1)


def join_metrics(
    activities: Iterable[Mapping[str, Any]], metrics: Iterable[Mapping[str, Any]]
) -> list[dict[str, Any]]:
    """Activities (not deleted, valid date) with their TRIMP attached."""
    trimp = {m["activity_id"]: m.get("trimp") for m in metrics}
    return [
        {**a, "trimp": trimp.get(a["activity_id"])}
        for a in activities
        if not a.get("deleted") and a["start_date_local"] >= MIN_VALID_DATE
    ]


def volume_rows(joined: Iterable[Mapping[str, Any]]) -> list[dict[str, Any]]:
    return weekly_volume(joined)


def training_load_rows(joined: Iterable[Mapping[str, Any]], today: date) -> list[dict[str, Any]]:
    """One row per day per sport group (and 'all'), from each group's first activity."""
    loads: dict[str, dict[date, float]] = defaultdict(lambda: defaultdict(float))
    counts: dict[str, dict[date, list[int]]] = defaultdict(lambda: defaultdict(lambda: [0, 0]))
    first: dict[str, date] = {}
    for a in joined:
        d = a["start_date_local"]
        for group in (a["sport_group"], ALL):
            first[group] = min(first.get(group, d), d)
            counts[group][d][0] += 1
            if a.get("trimp") is not None:
                loads[group][d] += a["trimp"]
                counts[group][d][1] += 1
    rows: list[dict[str, Any]] = []
    for group, start in sorted(first.items()):
        for row in training_load(loads[group], start, today):
            n, with_trimp = counts[group].get(row["date"], (0, 0))
            rows.append(
                {**row, "sport_group": group, "activities": n, "activities_with_trimp": with_trimp}
            )
    return rows
