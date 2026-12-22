"""Personal records (FR-13), computed from the activities table, and activity corrections.

Records come from each activity's best efforts and summary. Corrections are
applied first: an activity can be left out of the records, or counted as
another sport (for example a ride that was recorded as a run).
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Any

import polars as pl

from .trends_logic import FASTEST_PLAUSIBLE_RUN_MPS, MIN_VALID_DATE

RIDES = ("cycling", "mountain_biking")


@dataclass(frozen=True)
class Record:
    key: str
    sport: str
    label: str
    column: str
    lower_is_better: bool
    unit: str  # "clock", "pace", "speed", "km" or "m"
    metres: float | None = None  # For distance records: the distance, to check plausibility.


def _running() -> list[Record]:
    distances = [("1 km", 1000), ("1 mile", 1609.344), ("5 km", 5000), ("10 km", 10000),
                 ("15 km", 15000), ("Half marathon", 21097.5), ("Marathon", 42195)]
    durations = [("1 min", 60), ("3 min", 180), ("5 min", 300), ("10 min", 600),
                 ("20 min", 1200), ("60 min", 3600)]
    return [
        *(Record(f"running.time.{int(m)}", "running", f"Fastest {label}",
                 f"best_time_{int(m)}m", True, "clock", float(m)) for label, m in distances),
        *(Record(f"running.speed.{s}", "running", f"Best pace over {label}",
                 f"best_speed_{s}s", False, "pace") for label, s in durations),
    ]


def _ride(sport: str) -> list[Record]:
    return [
        Record(f"{sport}.longest", sport, "Longest ride", "distance_m", False, "km"),
        Record(f"{sport}.climb", sport, "Biggest climb in one ride", "gain_m", False, "m"),
        Record(f"{sport}.top_speed", sport, "Top speed (best 1 min)", "best_speed_60s", False, "speed"),
        Record(f"{sport}.speed.600", sport, "Best speed over 10 min", "best_speed_600s", False, "speed"),
        Record(f"{sport}.speed.3600", sport, "Best speed over 1 h", "best_speed_3600s", False, "speed"),
        Record(f"{sport}.time.20000", sport, "Fastest 20 km", "best_time_20000m", True, "clock", 20000.0),
        Record(f"{sport}.time.40000", sport, "Fastest 40 km", "best_time_40000m", True, "clock", 40000.0),
    ]


RECORDS: dict[str, list[Record]] = {
    "running": _running(),
    "cycling": _ride("cycling"),
    "mountain_biking": _ride("mountain_biking"),
    "hiking": [
        Record("hiking.longest", "hiking", "Longest hike", "distance_m", False, "km"),
        Record("hiking.climb", "hiking", "Biggest climb in one hike", "gain_m", False, "m"),
    ],
}


# ── Corrections ──────────────────────────────────────────────────────────────


def apply_overrides(activities: pl.DataFrame, overrides: Iterable[Mapping[str, Any]]) -> pl.DataFrame:
    """Activities with corrections applied.

    Adds `exclude_from_records` (bool), `sport_corrected` (bool) and
    `original_sport_group`; `sport_group` becomes the corrected sport.
    """
    rows = [o for o in overrides if o.get("activity_id") is not None]
    table = pl.DataFrame(
        {
            "activity_id": [int(o["activity_id"]) for o in rows],
            "_exclude": [bool(o.get("exclude_from_records")) for o in rows],
            "_sport": [o.get("sport_group") or None for o in rows],
            "correction_note": [o.get("note") or "" for o in rows],
        },
        schema={"activity_id": pl.Int64, "_exclude": pl.Boolean, "_sport": pl.String,
                "correction_note": pl.String},
    )
    frame = activities.drop([c for c in ("correction_note",) if c in activities.columns])
    frame = frame.join(table, on="activity_id", how="left")
    return frame.with_columns(
        pl.col("sport_group").alias("original_sport_group"),
        pl.coalesce(pl.col("_sport"), pl.col("sport_group")).alias("sport_group"),
        pl.col("_sport").is_not_null().alias("sport_corrected"),
        pl.col("_exclude").fill_null(False).alias("exclude_from_records"),
    ).drop("_sport", "_exclude")


# ── Records ──────────────────────────────────────────────────────────────────


def candidates(activities: pl.DataFrame) -> pl.DataFrame:
    """Activities that may hold records: valid date, not excluded, with `gain_m` added.

    `gain_m` is the terrain model's gain where it exists, Garmin's otherwise.
    """
    frame = activities.filter(pl.col("start_date_local") >= MIN_VALID_DATE)
    if "exclude_from_records" in frame.columns:
        frame = frame.filter(~pl.col("exclude_from_records").fill_null(False))
    terrain = pl.col("terrain_gain_m") if "terrain_gain_m" in frame.columns else pl.lit(None)
    return frame.with_columns(pl.coalesce(terrain, pl.col("elevation_gain_m")).alias("gain_m"))


def _efforts(frame: pl.DataFrame, record: Record) -> tuple[pl.DataFrame, int]:
    """The activities with a value for this record, in time order, and how many were implausible."""
    if record.column not in frame.columns:
        return frame.head(0), 0
    rows = frame.filter((pl.col("sport_group") == record.sport)
                        & pl.col(record.column).is_not_null() & (pl.col(record.column) > 0))
    dropped = 0
    if record.sport == "running":
        if record.metres is not None:
            plausible = record.metres / pl.col(record.column) <= FASTEST_PLAUSIBLE_RUN_MPS
        else:
            plausible = pl.col(record.column) <= FASTEST_PLAUSIBLE_RUN_MPS
        kept = rows.filter(plausible)
        dropped, rows = rows.height - kept.height, kept
    order = [c for c in ("start_time", "start_date_local", "activity_id") if c in rows.columns]
    return rows.sort(order), dropped


def history(frame: pl.DataFrame, record: Record) -> list[dict[str, Any]]:
    """Every time the record was set or beaten, oldest first, with the previous value."""
    rows, _ = _efforts(frame, record)
    out: list[dict[str, Any]] = []
    best: float | None = None
    for row in rows.iter_rows(named=True):
        value = float(row[record.column])
        if best is None or (value < best if record.lower_is_better else value > best):
            out.append({"date": row["start_date_local"], "activity_id": row["activity_id"],
                        "name": row.get("name"), "value": value, "previous": best})
            best = value
    return out


def current_records(frame: pl.DataFrame, sport: str) -> tuple[list[dict[str, Any]], int]:
    """The sport's records (one row per record that has a value) and the implausible efforts left out."""
    rows, dropped = [], 0
    for record in RECORDS.get(sport, []):
        _, implausible = _efforts(frame, record)
        dropped += implausible
        steps = history(frame, record)
        if not steps:
            continue
        latest = steps[-1]
        rows.append({"key": record.key, "record": record, "label": record.label,
                     "value": latest["value"], "date": latest["date"],
                     "activity_id": latest["activity_id"], "name": latest["name"],
                     "previous": latest["previous"], "times_set": len(steps)})
    return rows, dropped


def format_value(record: Record, value: float | None) -> str:
    if value is None:
        return "–"
    if record.unit == "clock":
        total = int(round(value))
        hours, rest = divmod(total, 3600)
        minutes, seconds = divmod(rest, 60)
        return f"{hours}:{minutes:02d}:{seconds:02d}" if hours else f"{minutes}:{seconds:02d}"
    if record.unit == "pace":
        minutes, seconds = divmod(int(round(1000 / value)), 60)
        return f"{minutes}:{seconds:02d} /km"
    if record.unit == "speed":
        return f"{value * 3.6:.1f} km/h"
    if record.unit == "km":
        return f"{value / 1000:.1f} km"
    return f"{value:.0f} m"


def sports_with_records(frame: pl.DataFrame) -> list[str]:
    present = set(frame["sport_group"].to_list())
    return [s for s in RECORDS if s in present]
