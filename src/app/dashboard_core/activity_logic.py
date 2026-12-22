"""What the Activities page shows, computed from the prepared tables and one activity's stream.

Plain values in, plain values out, so it can be tested without Streamlit or AWS.
"""

from __future__ import annotations

import math
import re
from collections.abc import Sequence
from datetime import date
from typing import Any

import polars as pl

from . import formatting as fmt

PACE_SPORTS = frozenset({"running", "hiking"})  # Shown as min/km; the others as km/h.
GAP_S = 30.0  # A longer pause between samples is not counted as moving time.
MIN_GAP_SPEED_MPS = 0.5  # ... unless the distance covered shows the athlete kept moving.
MIN_PACE_SPEED_MPS = 0.8  # Slower than this (about 21 min/km) is standing still, not a pace.
SMOOTHING_SAMPLES = 10
MIN_PARTIAL_SPLIT_M = 100.0

ZONE_LABELS = ("Below zone 1", "Zone 1", "Zone 2", "Zone 3", "Zone 4", "Zone 5")

STREAM_STATUS_TEXT = {
    "no_file": "Garmin has no original file for this activity, so only the summary is shown.",
    "unsupported_format": "The activity file is in a format that is not supported.",
    "parse_error": "The activity file could not be read.",
    "empty": "The activity file has no usable samples.",
}


# ── The list ─────────────────────────────────────────────────────────────────


def filter_activities(
    activities: pl.DataFrame,
    *,
    sports: Sequence[str] = (),
    date_from: date | None = None,
    date_to: date | None = None,
    min_km: float = 0.0,
    min_minutes: float = 0.0,
    intensities: Sequence[str] = (),
    name_query: str = "",
) -> pl.DataFrame:
    """Activities matching all filters (an empty selection means no restriction), newest first."""
    result = activities
    if sports:
        result = result.filter(pl.col("sport_group").is_in(list(sports)))
    if date_from is not None:
        result = result.filter(pl.col("start_date_local") >= date_from)
    if date_to is not None:
        result = result.filter(pl.col("start_date_local") <= date_to)
    if min_km > 0:
        result = result.filter(pl.col("distance_m").fill_null(0) >= min_km * 1000)
    if min_minutes > 0:
        result = result.filter(pl.col("duration_s").fill_null(0) >= min_minutes * 60)
    if intensities:
        result = result.filter(pl.col("intensity_class").is_in(list(intensities)))
    query = name_query.strip()
    if query:
        result = result.filter(
            pl.col("name").fill_null("").str.to_lowercase().str.contains(query.lower(), literal=True)
        )
    return result.sort(["start_time", "activity_id"], descending=True, nulls_last=True)


def list_table(activities: pl.DataFrame) -> pl.DataFrame:
    """The columns shown in the list. Numbers stay numeric so that sorting works."""
    terrain = (
        [pl.col("terrain_gain_m").round(0).alias("Terrain gain (m)")]
        if "terrain_gain_m" in activities.columns else []
    )
    return activities.select(
        pl.col("start_date_local").alias("Date"),
        pl.col("sport_group").replace_strict(fmt.SPORT_LABELS, default="Other").alias("Sport"),
        pl.col("name").alias("Name"),
        (pl.col("distance_m") / 1000).round(2).alias("Distance (km)"),
        (pl.col("duration_s") / 60).round(0).alias("Duration (min)"),
        pl.col("elevation_gain_m").round(0).alias("Garmin gain (m)"),
        *terrain,
        pl.col("avg_hr").round(0).alias("Avg HR"),
        pl.col("trimp").round(0).alias("TRIMP"),
        pl.col("intensity_class").alias("Intensity"),
        pl.col("stream_status").alias("Stream"),
    )


def activity_label(row: dict[str, Any]) -> str:
    sport = fmt.SPORT_LABELS.get(row.get("sport_group") or "other", "Other")
    return f"{row.get('start_date_local')} · {sport} · {row.get('name') or 'Unnamed'}"


# ── Summary values ───────────────────────────────────────────────────────────


def format_speed_for(sport_group: str | None, speed_mps: float | None) -> str:
    return fmt.format_pace(speed_mps) if sport_group in PACE_SPORTS else fmt.format_speed(speed_mps)


def format_clock(seconds: float | None) -> str:
    """'4:05' under an hour, '1:04:05' from one hour up."""
    if seconds is None or (isinstance(seconds, float) and math.isnan(seconds)):
        return fmt.DASH
    total = int(round(seconds))
    hours, rest = divmod(total, 3600)
    minutes, secs = divmod(rest, 60)
    return f"{hours}:{minutes:02d}:{secs:02d}" if hours else f"{minutes}:{secs:02d}"


def zone_rows(row: dict[str, Any]) -> tuple[list[dict[str, Any]], str | None]:
    """Seconds and share per zone, and a note on where the zones come from. ([], None) if absent."""
    seconds = [row.get(f"hr_zone_s_{i}") for i in range(6)]
    if all(value is None for value in seconds):
        return [], None
    values = [value or 0.0 for value in seconds]
    total = sum(values) or 1.0
    rows = [
        {"zone": label, "seconds": value, "share": value / total}
        for label, value in zip(ZONE_LABELS, values, strict=True)
    ]
    source = row.get("zone_source")
    if source == "garmin_activity":
        note = "Time in zones is Garmin's own figure, using the zones set when the activity was recorded."
    elif source == "custom_zones":
        note = "Time in zones is computed from the heart-rate samples with your zones (Settings)."
    else:
        note = f"Time in zones is computed from the heart-rate stream with your current zones ({source})."
    return rows, note


_BEST_TIME = re.compile(r"^best_time_(\d+)m$")
_BEST_SPEED = re.compile(r"^best_speed_(\d+)s$")


def best_efforts(row: dict[str, Any]) -> list[dict[str, str]]:
    """The activity's best efforts: fastest times over set distances, best speeds over set durations."""
    group = row.get("sport_group")
    times: list[tuple[int, str]] = []
    speeds: list[tuple[int, str]] = []
    for key, value in row.items():
        if value is None or (isinstance(value, float) and math.isnan(value)):
            continue
        if match := _BEST_TIME.match(key):
            metres = int(match.group(1))
            label = f"{metres / 1000:.1f} km" if metres >= 1000 else f"{metres} m"
            times.append((metres, f"{label}\t{format_clock(value)}"))
        elif match := _BEST_SPEED.match(key):
            seconds = int(match.group(1))
            label = f"{seconds // 3600} h" if seconds % 3600 == 0 else (
                f"{seconds // 60} min" if seconds >= 60 else f"{seconds} s"
            )
            speeds.append((seconds, f"{label}\t{format_speed_for(group, value)}"))
    rows = [{"Effort": "Fastest " + text.split("\t")[0], "Result": text.split("\t")[1]}
            for _, text in sorted(times)]
    rows += [{"Effort": "Best over " + text.split("\t")[0], "Result": text.split("\t")[1]}
             for _, text in sorted(speeds)]
    return rows


# ── Stream processing ────────────────────────────────────────────────────────


def sample_indices(values: Sequence[float | None], max_points: int = 1500) -> list[int]:
    """Indices to plot: all of them if few, else the lowest and highest value of each bucket.

    Keeping both extremes preserves peaks (a heart-rate spike) that plain
    every-nth-sample thinning would remove. The first sample of each bucket is
    kept too, so gaps in the data stay visible.
    """
    count = len(values)
    if count <= max_points:
        return list(range(count))
    buckets = max(max_points // 3, 1)
    keep: set[int] = set()
    for bucket in range(buckets):
        low = bucket * count // buckets
        high = (bucket + 1) * count // buckets
        keep.add(low)
        present = [(values[i], i) for i in range(low, high) if values[i] is not None]
        if present:
            keep.add(min(present)[1])
            keep.add(max(present)[1])
    return sorted(keep)


def evenly_spaced_indices(count: int, max_points: int = 1500) -> list[int]:
    if count <= max_points:
        return list(range(count))
    return sorted({round(i * (count - 1) / (max_points - 1)) for i in range(max_points)})


def smooth(values: Sequence[float | None], window: int = SMOOTHING_SAMPLES) -> list[float | None]:
    """Trailing moving average that ignores missing samples."""
    out: list[float | None] = []
    recent: list[float] = []
    for value in values:
        if value is None:
            out.append(None)
            continue
        recent.append(value)
        if len(recent) > window:
            recent.pop(0)
        out.append(sum(recent) / len(recent))
    return out


def pace_minutes(speed_mps: float | None) -> float | None:
    """Minutes per km from a speed, or None when too slow to be a pace."""
    if speed_mps is None or speed_mps < MIN_PACE_SPEED_MPS:
        return None
    return 1000 / speed_mps / 60


def column(stream: pl.DataFrame, name: str) -> list[float | None]:
    return stream[name].to_list() if name in stream.columns else [None] * stream.height


def km_splits(stream: pl.DataFrame, split_m: float = 1000.0) -> list[dict[str, Any]]:
    """Time and average heart rate for each kilometre, from the distance recorded in the stream.

    Time counts moving time only: a pause longer than 30 s that covers no
    distance is left out, the same rule the best efforts use. The last,
    incomplete kilometre is included when it is at least 100 m long.
    """
    if "distance_m" not in stream.columns or "t_offset_s" not in stream.columns:
        return []
    times = column(stream, "t_offset_s")
    dists = column(stream, "distance_m")
    heart = column(stream, "hr")

    points = [(t, d, h) for t, d, h in zip(times, dists, heart, strict=True)
              if t is not None and d is not None]
    if len(points) < 2:
        return []

    moving = 0.0
    last_t, last_d = points[0][0], points[0][1]
    boundary = split_m
    boundary_moving = 0.0
    hr_values: list[float] = []
    splits: list[dict[str, Any]] = []
    prev_moving = 0.0

    for t, d, h in points[1:]:
        if d < last_d:  # Distance went backwards: ignore the sample.
            continue
        dt = t - last_t
        counted = dt > 0 and (dt <= GAP_S or (d - last_d) / dt >= MIN_GAP_SPEED_MPS)
        step = dt if counted else 0.0
        prev_moving = moving
        moving += step
        while d >= boundary and d > last_d:
            fraction = (boundary - last_d) / (d - last_d)
            at_boundary = prev_moving + fraction * (moving - prev_moving)
            splits.append(_split(len(splits) + 1, split_m, at_boundary - boundary_moving, hr_values))
            boundary_moving = at_boundary
            boundary += split_m
            hr_values = []
        if h is not None:
            hr_values.append(h)
        last_t, last_d = t, d

    remainder = last_d - (boundary - split_m)
    if remainder >= MIN_PARTIAL_SPLIT_M and moving > boundary_moving:
        splits.append(_split(len(splits) + 1, remainder, moving - boundary_moving, hr_values))
    return splits


def _split(number: int, metres: float, seconds: float, hr_values: list[float]) -> dict[str, Any]:
    return {
        "split": number,
        "distance_m": metres,
        "seconds": seconds,
        "speed_mps": metres / seconds if seconds > 0 else None,
        "avg_hr": sum(hr_values) / len(hr_values) if hr_values else None,
    }


def route_points(stream: pl.DataFrame, max_points: int = 1500) -> tuple[list[float], list[float]]:
    """Latitudes and longitudes of the route (empty lists if the activity has no GPS)."""
    if "lat" not in stream.columns or "lon" not in stream.columns:
        return [], []
    pairs = [(la, lo) for la, lo in zip(column(stream, "lat"), column(stream, "lon"), strict=True)
             if la is not None and lo is not None]
    keep = evenly_spaced_indices(len(pairs), max_points)
    return [pairs[i][0] for i in keep], [pairs[i][1] for i in keep]
