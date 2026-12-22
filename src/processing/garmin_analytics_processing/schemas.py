"""Arrow schemas of the curated Iceberg tables. All fields are nullable."""

from __future__ import annotations

import pyarrow as pa

from .daily import DAILY_COLUMNS
from .stage_a import METRIC_BEST_COLUMNS

TS = pa.timestamp("us", tz="UTC")

ACTIVITIES = pa.schema(
    [
        ("activity_id", pa.int64()),
        ("name", pa.string()),
        ("sport_type", pa.string()),
        ("sport_group", pa.string()),
        ("start_time", TS),
        ("start_date_local", pa.date32()),
        ("duration_s", pa.float64()),
        ("moving_s", pa.float64()),
        ("distance_m", pa.float64()),
        ("elevation_gain_m", pa.float64()),
        ("avg_hr", pa.float64()),
        ("max_hr", pa.float64()),
        ("calories", pa.float64()),
        ("avg_speed_mps", pa.float64()),
        ("stream_status", pa.string()),
        ("sample_count", pa.int64()),
        ("values_cleared", pa.int64()),
        ("deleted", pa.bool_()),
        ("processed_at", TS),
    ]
)

ACTIVITY_METRICS = pa.schema(
    [
        ("activity_id", pa.int64()),
        ("start_date_local", pa.date32()),
        ("sport_group", pa.string()),
        *((f"hr_zone_s_{i}", pa.float64()) for i in range(6)),
        ("zone_source", pa.string()),
        ("trimp", pa.float64()),
        ("trimp_method", pa.string()),
        ("hr_rest_used", pa.float64()),
        ("hr_rest_source", pa.string()),
        ("hr_max_used", pa.float64()),
        ("intensity_class", pa.string()),
        *((column, pa.float64()) for column in METRIC_BEST_COLUMNS),
    ]
)

ACTIVITY_STREAMS = pa.schema(
    [
        ("activity_id", pa.int64()),
        ("start_time", TS),
        ("t_offset_s", pa.float64()),
        ("lat", pa.float64()),
        ("lon", pa.float64()),
        ("hr", pa.float64()),
        ("speed_mps", pa.float64()),
        ("altitude_m", pa.float64()),
        ("distance_m", pa.float64()),
        ("cadence", pa.float64()),
        ("power_w", pa.float64()),
        ("temperature_c", pa.float64()),
    ]
)

DAILY_METRICS = pa.schema(
    [("date", pa.date32()), *((column, pa.float64()) for column in DAILY_COLUMNS)]
)

TRAINING_LOAD = pa.schema(
    [
        ("date", pa.date32()),
        ("sport_group", pa.string()),
        ("daily_trimp", pa.float64()),
        ("acute", pa.float64()),
        ("chronic", pa.float64()),
        ("acwr", pa.float64()),
        ("form", pa.float64()),
        ("activities", pa.int64()),
        ("activities_with_trimp", pa.int64()),
    ]
)

VOLUME = pa.schema(
    [
        ("week_start", pa.date32()),
        ("iso_week", pa.string()),
        ("sport_group", pa.string()),
        ("count", pa.int64()),
        ("count_with_trimp", pa.int64()),
        ("distance_m", pa.float64()),
        ("duration_s", pa.float64()),
        ("elevation_gain_m", pa.float64()),
        ("calories", pa.float64()),
        ("trimp", pa.float64()),
    ]
)

TABLES: dict[str, pa.Schema] = {
    "activities": ACTIVITIES,
    "activity_metrics": ACTIVITY_METRICS,
    "activity_streams": ACTIVITY_STREAMS,
    "daily_metrics": DAILY_METRICS,
    "training_load": TRAINING_LOAD,
    "volume": VOLUME,
}
