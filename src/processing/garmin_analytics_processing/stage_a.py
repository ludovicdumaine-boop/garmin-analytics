"""Stage A: one raw activity -> activity row, metrics row and stream samples.

Plain Python only (no pyarrow), so it is fully unit-testable.

Zone time: Garmin's own per-activity figures (hrTimeInZone_1..5) are used
when present, because they were computed with the zones configured when the
activity was recorded. Otherwise zones come from the current Garmin Connect
zones (or % of HRmax) applied to the HR stream.

TRIMP: from the HR stream when there is one; otherwise Banister's average
form from the activity's average HR; otherwise empty (decision 4: no estimate).
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

from garmin_analytics_analytics.best_efforts import (
    DURATIONS_S,
    RIDE_DISTANCES_M,
    RUN_DISTANCES_M,
    best_speeds,
    best_times,
)
from garmin_analytics_analytics.intensity import intensity_class
from garmin_analytics_analytics.sports import sport_group
from garmin_analytics_analytics.streams import sample_durations
from garmin_analytics_analytics.trimp import trimp_from_average, trimp_from_stream
from garmin_analytics_analytics.zones import (
    HrZones,
    time_in_zones,
    zones_from_garmin,
    zones_from_hr_max,
)

from .context import ActivityContext
from .fit_parser import UnsupportedFormatError, parse_original
from .summary import ActivitySummary, clean_samples

BEST_DISTANCES = {"running": RUN_DISTANCES_M, "cycling": RIDE_DISTANCES_M,
                  "mountain_biking": RIDE_DISTANCES_M}


def speed_column(seconds: int) -> str:
    return f"best_speed_{seconds}s"


def time_column(metres: float) -> str:
    return f"best_time_{int(metres)}m"


METRIC_BEST_COLUMNS = (
    *(speed_column(s) for s in DURATIONS_S),
    *(time_column(m) for m in (*RUN_DISTANCES_M, *RIDE_DISTANCES_M)),
)


@dataclass
class ProcessedActivity:
    activity: dict[str, Any]
    metrics: dict[str, Any]
    samples: list[dict[str, Any]]  # Empty when the activity has no usable stream.


def process_activity(
    metadata: dict[str, Any], zip_bytes: bytes | None, ctx: ActivityContext
) -> ProcessedActivity:
    """Raises pydantic.ValidationError if the summary is unusable (no ID or start)."""
    summary = ActivitySummary.model_validate(metadata)
    # A sport correction made on the dashboard wins over Garmin's activity type.
    group = ctx.sport_overrides.get(summary.activity_id) or sport_group(summary.type_key)
    assert summary.start_time is not None  # Guaranteed by validation.
    settings = ctx.settings

    samples, status, cleared = _load_samples(zip_bytes)

    garmin_zones = zones_from_garmin(ctx.zones_response, group)
    zones = garmin_zones or zones_from_hr_max(ctx.fallback_hr_max)
    hr_max = int(settings.hr_max) if settings.hr_max else zones.hr_max
    custom = settings.custom_zones_apply(group)
    if custom:
        zones = HrZones(floors=settings.custom_floors, hr_max=hr_max, source="custom_zones")  # type: ignore[arg-type]
    elif hr_max != zones.hr_max:
        zones = HrZones(floors=zones.floors, hr_max=hr_max, source=zones.source)
    if settings.hr_rest:
        hr_rest, hr_rest_source = float(settings.hr_rest), "setting"
    else:
        hr_rest, hr_rest_source = ctx.resting_hr.get(summary.start_date_local)

    t = [(s["timestamp"] - samples[0]["timestamp"]).total_seconds() for s in samples]
    durations = sample_durations(t)
    hr = [s["hr"] for s in samples]
    has_hr_stream = any(v is not None for v in hr)

    if custom and has_hr_stream:
        # Your own zones, applied to the heart-rate samples (same rule for every activity).
        zone_seconds, zone_source = time_in_zones(hr, durations, zones), "custom_zones"
    else:
        zone_seconds, zone_source = _zone_seconds(summary, hr, durations, zones, has_hr_stream)

    if has_hr_stream:
        trimp = trimp_from_stream(hr, durations, hr_rest, zones.hr_max, ctx.trimp_coefficients)
        trimp_method = "stream"
    else:
        trimp = trimp_from_average(
            summary.average_hr, summary.moving_duration or summary.duration,
            hr_rest, zones.hr_max, ctx.trimp_coefficients,
        )
        trimp_method = "avg_hr" if trimp is not None else None

    metrics: dict[str, Any] = {
        "activity_id": summary.activity_id,
        "start_date_local": summary.start_date_local,
        "sport_group": group,
        **{f"hr_zone_s_{i}": (zone_seconds[i] if zone_seconds else None) for i in range(6)},
        "zone_source": zone_source,
        "trimp": trimp,
        "trimp_method": trimp_method,
        "hr_rest_used": hr_rest,
        "hr_rest_source": hr_rest_source,
        "hr_max_used": float(zones.hr_max),
        "intensity_class": (intensity_class(zone_seconds, settings.thresholds)
                            if zone_seconds else "unknown"),
        **{column: None for column in METRIC_BEST_COLUMNS},
    }
    metrics.update(_best_efforts(samples, t, group))

    activity = {
        "activity_id": summary.activity_id,
        "name": summary.name,
        "sport_type": summary.type_key,
        "sport_group": group,
        "start_time": summary.start_time,
        "start_date_local": summary.start_date_local,
        "duration_s": summary.duration,
        "moving_s": summary.moving_duration,
        "distance_m": summary.distance,
        "elevation_gain_m": summary.elevation_gain,
        "avg_hr": summary.average_hr,
        "max_hr": summary.max_hr,
        "calories": summary.calories,
        "avg_speed_mps": summary.average_speed,
        "stream_status": status,
        "sample_count": len(samples),
        "values_cleared": cleared,
        "deleted": False,
        "processed_at": datetime.now(tz=timezone.utc),
    }
    stream_rows = [
        {"activity_id": summary.activity_id, "start_time": summary.start_time,
         "t_offset_s": offset, **{k: v for k, v in s.items() if k != "timestamp"}}
        for s, offset in zip(samples, t, strict=True)
    ]
    return ProcessedActivity(activity=activity, metrics=metrics, samples=stream_rows)


def _load_samples(zip_bytes: bytes | None) -> tuple[list[dict[str, Any]], str, int]:
    if zip_bytes is None:
        return [], "no_file", 0
    try:
        parsed = parse_original(zip_bytes)
    except UnsupportedFormatError:
        return [], "unsupported_format", 0
    except Exception:  # noqa: BLE001 - any decoding failure: keep the summary, drop the stream.
        return [], "parse_error", 0
    samples, cleared = clean_samples(parsed.samples)
    return samples, ("ok" if samples else "empty"), cleared


def _zone_seconds(
    summary: ActivitySummary, hr: list[float | None], durations: list[float], zones: Any,
    has_hr_stream: bool,
) -> tuple[list[float] | None, str | None]:
    garmin = summary.garmin_zone_seconds
    if garmin is not None:
        # Garmin reports Zones 1-5 only; time below Zone 1 is the remainder.
        total = summary.moving_duration or summary.duration or sum(garmin)
        return [max(0.0, total - sum(garmin)), *garmin], "garmin_activity"
    if has_hr_stream:
        return time_in_zones(hr, durations, zones), zones.source
    return None, None


def _best_efforts(samples: list[dict[str, Any]], t: list[float], group: str) -> dict[str, Any]:
    points = [(ti, s["distance_m"]) for ti, s in zip(t, samples, strict=True)
              if s["distance_m"] is not None]
    if len(points) < 2:
        return {}
    # Real time, not active time: best efforts split the stream at gaps themselves.
    times = [p[0] for p in points]
    distance = [p[1] for p in points]
    out: dict[str, Any] = {
        speed_column(s): v for s, v in best_speeds(times, distance, DURATIONS_S).items()
    }
    targets = BEST_DISTANCES.get(group)
    if targets:
        out.update({time_column(m): v for m, v in best_times(times, distance, targets).items()})
    return out
