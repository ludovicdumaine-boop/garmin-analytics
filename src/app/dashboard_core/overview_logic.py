"""What the Overview page shows, computed from the prepared tables.

All functions take Polars DataFrames or plain dicts and return plain values, so
they can be tested without Streamlit or AWS.
"""

from __future__ import annotations

from collections.abc import Mapping
from datetime import date, datetime, timedelta
from typing import Any

import polars as pl

# Commonly cited reference band for the acute:chronic workload ratio
# (Gabbett, T.J. 2016, Br J Sports Med 50:273-280). Indicative, not a diagnosis.
ACWR_LOW = 0.8
ACWR_HIGH = 1.3

SPORT_ORDER = ("all", "running", "cycling", "mountain_biking", "hiking", "other")
WEEK_METRICS = ("count", "distance_m", "duration_s", "elevation_gain_m")


def latest_load(training_load: pl.DataFrame, sport_group: str = "all") -> dict[str, Any] | None:
    """The most recent training-load row of a sport group."""
    rows = training_load.filter(pl.col("sport_group") == sport_group).sort("date", descending=True)
    return rows.head(1).to_dicts()[0] if rows.height else None


def acwr_status(acwr: float | None) -> str:
    """'below', 'within' or 'above' the reference band, or 'unknown' without a value."""
    if acwr is None:
        return "unknown"
    if acwr < ACWR_LOW:
        return "below"
    return "within" if acwr <= ACWR_HIGH else "above"


def recent_coverage(
    training_load: pl.DataFrame, as_of: date, days: int = 28, sport_group: str = "all"
) -> tuple[int, int]:
    """(activities with TRIMP, all activities) in the `days` days up to `as_of`."""
    window = training_load.filter(
        (pl.col("sport_group") == sport_group)
        & (pl.col("date") > as_of - timedelta(days=days))
        & (pl.col("date") <= as_of)
    )
    total = window["activities"].sum() or 0
    with_trimp = window["activities_with_trimp"].sum() or 0
    return int(with_trimp), int(total)


def load_series(training_load: pl.DataFrame, as_of: date, days: int = 90) -> pl.DataFrame:
    """Daily TRIMP and the acute and chronic lines for the last `days` days (all sports)."""
    return (
        training_load.filter(
            (pl.col("sport_group") == "all") & (pl.col("date") > as_of - timedelta(days=days))
        )
        .select("date", "daily_trimp", "acute", "chronic")
        .sort("date")
    )


def week_comparison(volume: pl.DataFrame, today: date) -> list[dict[str, Any]]:
    """This week (Monday to today) against last week, per sport group.

    'all' is always first; a sport appears only if it had an activity in either week.
    """
    this_monday = today - timedelta(days=today.weekday())
    last_monday = this_monday - timedelta(days=7)

    def week(monday: date) -> dict[str, dict[str, Any]]:
        rows = volume.filter(pl.col("week_start") == monday).to_dicts()
        return {row["sport_group"]: row for row in rows}

    now, before = week(this_monday), week(last_monday)

    def metrics(row: Mapping[str, Any] | None) -> dict[str, float]:
        return {m: float((row or {}).get(m) or 0.0) for m in WEEK_METRICS}

    result = []
    for sport in SPORT_ORDER:
        current, previous = metrics(now.get(sport)), metrics(before.get(sport))
        if sport != "all" and not current["count"] and not previous["count"]:
            continue
        result.append({"sport": sport, "this": current, "last": previous})
    return result


def hours_since(iso: str | None, now: datetime) -> float | None:
    if not iso:
        return None
    return (now - datetime.fromisoformat(iso)).total_seconds() / 3600


def sync_freshness(
    status: Mapping[str, Any], now: datetime, stale_after_hours: float = 36.0
) -> dict[str, Any]:
    """How old the last ingestion and processing runs are, and whether the sync looks stale.

    The ingestion record only exists after the first run of the current ingestion
    code; until then its age is None and the sync is not called stale.
    """
    ingestion = status.get("ingestion") or {}
    processing = status.get("processing") or {}
    ingestion_age = hours_since(ingestion.get("recorded_at"), now)
    return {
        "ingestion_age_h": ingestion_age,
        "processing_age_h": hours_since(processing.get("recorded_at"), now),
        "stale": ingestion_age is not None and ingestion_age > stale_after_hours,
        # Set only when the whole run failed (for example Garmin refused the token).
        "ingestion_error": ingestion.get("error_message"),
    }
