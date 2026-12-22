"""What the Trends page shows, computed in memory from the activities table.

The activities table (about 2,200 rows) has everything per activity, including
the terrain elevation, so every trend is computed from it for any window, sport
and period. The training-load and daily-metrics tables are used for load,
resting HR and VO2 max. Plain Polars in, Polars out: testable without Streamlit.
"""

from __future__ import annotations

from datetime import date, timedelta

import polars as pl

# Same rule as processing (stage_c.MIN_VALID_DATE): a watch with an unset clock
# records 2000-01-01, so such activities are left out of every trend.
MIN_VALID_DATE = date(2006, 1, 1)

WINDOWS: dict[str, int | None] = {
    "4 weeks": 28, "3 months": 91, "6 months": 182, "12 months": 365, "All time": None,
}
DEFAULT_WINDOW = "12 months"

METRICS = {
    "Distance (km)": "distance_km",
    "Duration (h)": "duration_h",
    "Elevation gain (m)": "elevation_m",
    "Activities": "count",
}

INTENSITY_ORDER = ("easy", "moderate", "hard", "unknown")
ZONE_NAMES = ("Below zone 1", "Zone 1", "Zone 2", "Zone 3", "Zone 4", "Zone 5")

RUN_BEST = {"1 km": ("best_time_1000m", 1000.0), "5 km": ("best_time_5000m", 5000.0),
            "10 km": ("best_time_10000m", 10000.0),
            "Half marathon": ("best_time_21097m", 21097.5)}
# Faster than this is not a run (2:30 /km). It catches mis-tagged rides such as
# activity 571545512 until P4 lets you correct a record.
FASTEST_PLAUSIBLE_RUN_MPS = 1000 / 150
BEST_SPEED_DURATIONS = {"1 min": 60, "3 min": 180, "5 min": 300, "10 min": 600,
                        "20 min": 1200, "60 min": 3600}


# ── Selection ────────────────────────────────────────────────────────────────


def window_bounds(choice: str, today: date, first_day: date) -> tuple[date, date]:
    days = WINDOWS[choice]
    return (first_day if days is None else max(first_day, today - timedelta(days=days - 1))), today


def usable(activities: pl.DataFrame) -> pl.DataFrame:
    """Activities with a valid date. Terrain columns are added (empty) if missing."""
    frame = activities.filter(pl.col("start_date_local") >= MIN_VALID_DATE)
    for column in ("terrain_gain_m", "terrain_status"):
        if column not in frame.columns:
            frame = frame.with_columns(pl.lit(None, dtype=pl.Float64 if column.endswith("_m")
                                              else pl.String).alias(column))
    return frame


def select(activities: pl.DataFrame, sport: str, start: date, end: date) -> pl.DataFrame:
    frame = activities.filter(pl.col("start_date_local").is_between(start, end))
    return frame if sport == "all" else frame.filter(pl.col("sport_group") == sport)


def period_start(granularity: str) -> pl.Expr:
    """Monday of the week, or the first day of the month."""
    return pl.col("start_date_local").dt.truncate("1w" if granularity == "Week" else "1mo")


def elevation_expr(source: str) -> pl.Expr:
    """Gain of each activity from the chosen source.

    "Terrain model" uses Garmin's figure where the activity has no terrain data
    (no GPS track), so totals still include every activity.
    """
    if source == "Terrain model":
        return pl.coalesce(pl.col("terrain_gain_m"), pl.col("elevation_gain_m")).fill_null(0.0)
    return pl.col("elevation_gain_m").fill_null(0.0)


# ── Volume ───────────────────────────────────────────────────────────────────


def volume(activities: pl.DataFrame, granularity: str, source: str) -> pl.DataFrame:
    """Per period and sport: distance (km), duration (h), elevation (m), count."""
    if activities.height == 0:
        return pl.DataFrame(schema={"period": pl.Date, "sport_group": pl.String,
                                    "distance_km": pl.Float64, "duration_h": pl.Float64,
                                    "elevation_m": pl.Float64, "count": pl.UInt32})
    return (
        activities.with_columns(period_start(granularity).alias("period"))
        .group_by("period", "sport_group")
        .agg(
            (pl.col("distance_m").fill_null(0).sum() / 1000).alias("distance_km"),
            (pl.col("duration_s").fill_null(0).sum() / 3600).alias("duration_h"),
            elevation_expr(source).sum().alias("elevation_m"),
            pl.len().alias("count"),
        )
        .sort("period", "sport_group")
    )


def period_totals(volume_frame: pl.DataFrame) -> pl.DataFrame:
    """All sports together per period, with the change from the previous period."""
    totals = volume_frame.group_by("period").agg(
        pl.col("distance_km", "duration_h", "elevation_m", "count").sum()
    ).sort("period")
    return totals.with_columns(
        ((pl.col(c) / pl.col(c).shift(1) - 1) * 100).alias(f"{c}_change_pct")
        for c in ("distance_km", "duration_h", "elevation_m", "count")
    )


def rolling_volume(activities: pl.DataFrame, start: date, end: date) -> pl.DataFrame:
    """Daily distance with 7- and 28-day rolling sums (km), every day in the window."""
    days = pl.DataFrame({"date": pl.date_range(start - timedelta(days=27), end, "1d", eager=True)})
    daily = activities.group_by(pl.col("start_date_local").alias("date")).agg(
        (pl.col("distance_m").fill_null(0).sum() / 1000).alias("km")
    )
    frame = days.join(daily, on="date", how="left").with_columns(pl.col("km").fill_null(0.0))
    # Rolling sums from the running total: works the same in every Polars version.
    total = pl.col("km").cum_sum()
    frame = frame.with_columns(
        (total - total.shift(7, fill_value=0.0)).alias("km_7d"),
        (total - total.shift(28, fill_value=0.0)).alias("km_28d"),
    )
    return frame.filter(pl.col("date") >= start)


def year_over_year(activities: pl.DataFrame, years: int = 5) -> pl.DataFrame:
    """Distance (km) per calendar month for the last `years` years."""
    if activities.height == 0:
        return pl.DataFrame(schema={"year": pl.Int32, "month": pl.Int8, "distance_km": pl.Float64})
    last_year = activities["start_date_local"].max().year  # type: ignore[union-attr]
    return (
        activities.filter(pl.col("start_date_local").dt.year() > last_year - years)
        .group_by(pl.col("start_date_local").dt.year().alias("year"),
                  pl.col("start_date_local").dt.month().alias("month"))
        .agg((pl.col("distance_m").fill_null(0).sum() / 1000).alias("distance_km"))
        .sort("year", "month")
    )


# ── Intensity and heart rate ────────────────────────────────────────────────


def hr_coverage(activities: pl.DataFrame) -> tuple[int, int]:
    """(activities with heart-rate based figures, all activities)."""
    known = activities.filter(pl.col("intensity_class").fill_null("unknown") != "unknown").height
    return known, activities.height


def intensity_shares(activities: pl.DataFrame, granularity: str) -> pl.DataFrame:
    """Share (0-1) of easy, moderate and hard sessions per period, among those with HR."""
    frame = activities.filter(pl.col("intensity_class").is_in(["easy", "moderate", "hard"]))
    if frame.height == 0:
        return pl.DataFrame(schema={"period": pl.Date, "intensity_class": pl.String,
                                    "count": pl.UInt32, "share": pl.Float64})
    counts = frame.with_columns(period_start(granularity).alias("period")).group_by(
        "period", "intensity_class").agg(pl.len().alias("count"))
    return counts.with_columns(
        (pl.col("count") / pl.col("count").sum().over("period")).alias("share")
    ).sort("period", "intensity_class")


def zone_hours(activities: pl.DataFrame, granularity: str) -> pl.DataFrame:
    """Hours in each heart-rate zone per period (long format: period, zone, hours)."""
    columns = [f"hr_zone_s_{i}" for i in range(6)]
    if activities.height == 0 or not set(columns) <= set(activities.columns):
        return pl.DataFrame(schema={"period": pl.Date, "zone": pl.String, "hours": pl.Float64})
    wide = activities.with_columns(period_start(granularity).alias("period")).group_by(
        "period").agg((pl.col(c).fill_null(0).sum() / 3600).alias(name)
                      for c, name in zip(columns, ZONE_NAMES, strict=True))
    return wide.unpivot(index="period", variable_name="zone", value_name="hours").sort("period")


def resting_hr(daily: pl.DataFrame, start: date, end: date) -> pl.DataFrame:
    """Garmin's resting HR per day with a 7-day rolling mean (days without a value are skipped)."""
    if "resting_hr" not in daily.columns or daily.height == 0:
        return pl.DataFrame(schema={"date": pl.Date, "resting_hr": pl.Float64,
                                    "rolling_7d": pl.Float64})
    frame = (
        daily.select("date", "resting_hr").drop_nulls()
        .filter(pl.col("date").is_between(start, end)).sort("date")
    )
    if frame.height == 0:
        return frame.with_columns(pl.lit(None, dtype=pl.Float64).alias("rolling_7d"))
    return frame.with_columns(
        pl.col("resting_hr").rolling_mean_by("date", window_size="7d").alias("rolling_7d")
    )


def average_hr(activities: pl.DataFrame, granularity: str) -> pl.DataFrame:
    """Mean of the activities' average HR per period and sport."""
    frame = activities.filter(pl.col("avg_hr").is_not_null())
    if frame.height == 0:
        return pl.DataFrame(schema={"period": pl.Date, "sport_group": pl.String,
                                    "avg_hr": pl.Float64})
    return frame.with_columns(period_start(granularity).alias("period")).group_by(
        "period", "sport_group").agg(pl.col("avg_hr").mean()).sort("period", "sport_group")


def load_series(training_load: pl.DataFrame, sport: str, start: date, end: date) -> pl.DataFrame:
    return training_load.filter(
        (pl.col("sport_group") == sport) & pl.col("date").is_between(start, end)
    ).sort("date")


def trimp_coverage(activities: pl.DataFrame, granularity: str) -> pl.DataFrame:
    """Share of activities with a TRIMP per period."""
    if activities.height == 0:
        return pl.DataFrame(schema={"period": pl.Date, "share": pl.Float64, "count": pl.UInt32})
    return activities.with_columns(period_start(granularity).alias("period")).group_by(
        "period").agg(pl.col("trimp").is_not_null().mean().alias("share"),
                      pl.len().alias("count")).sort("period")


# ── Pace and speed ───────────────────────────────────────────────────────────


def running_best_paces(activities: pl.DataFrame, granularity: str) -> tuple[pl.DataFrame, int]:
    """Best pace (min/km) per period for 1 km, 5 km, 10 km and the half marathon.

    Returns the long table (period, distance, pace_min_km) and how many
    implausibly fast efforts were left out.
    """
    runs = activities.filter(pl.col("sport_group") == "running")
    parts, dropped = [], 0
    for label, (column, metres) in RUN_BEST.items():
        if column not in runs.columns:
            continue
        efforts = runs.filter(pl.col(column).is_not_null() & (pl.col(column) > 0))
        plausible = efforts.filter(metres / pl.col(column) <= FASTEST_PLAUSIBLE_RUN_MPS)
        dropped += efforts.height - plausible.height
        if plausible.height == 0:
            continue
        parts.append(
            plausible.with_columns(period_start(granularity).alias("period"))
            .group_by("period").agg((pl.col(column).min() / 60 / (metres / 1000)).alias("pace_min_km"))
            .with_columns(pl.lit(label).alias("distance"))
            .select("period", "distance", "pace_min_km")
        )
    if not parts:
        return pl.DataFrame(schema={"period": pl.Date, "distance": pl.String,
                                    "pace_min_km": pl.Float64}), dropped
    return pl.concat(parts).sort("period", "distance"), dropped


def average_speed(activities: pl.DataFrame, granularity: str,
                  sports: tuple[str, ...] = ("cycling", "mountain_biking")) -> pl.DataFrame:
    """Median of the activities' average speed (km/h) per period, for ride sports."""
    frame = activities.filter(pl.col("sport_group").is_in(list(sports))
                              & pl.col("avg_speed_mps").is_not_null())
    if frame.height == 0:
        return pl.DataFrame(schema={"period": pl.Date, "sport_group": pl.String,
                                    "speed_kmh": pl.Float64})
    return frame.with_columns(period_start(granularity).alias("period")).group_by(
        "period", "sport_group").agg((pl.col("avg_speed_mps").median() * 3.6).alias("speed_kmh")
                                     ).sort("period", "sport_group")


def hiking_paces(activities: pl.DataFrame, granularity: str) -> pl.DataFrame:
    """Hiking pace per period (min/km): on moving time, and on elapsed time."""
    frame = activities.filter((pl.col("sport_group") == "hiking")
                              & (pl.col("distance_m").fill_null(0) > 0))
    if frame.height == 0:
        return pl.DataFrame(schema={"period": pl.Date, "moving": pl.Float64,
                                    "elapsed": pl.Float64})
    return frame.with_columns(period_start(granularity).alias("period")).group_by("period").agg(
        (pl.coalesce("moving_s", "duration_s").sum() / 60 / (pl.col("distance_m").sum() / 1000)
         ).alias("moving"),
        (pl.col("duration_s").sum() / 60 / (pl.col("distance_m").sum() / 1000)).alias("elapsed"),
    ).sort("period")


def best_speed_curve(activities: pl.DataFrame) -> pl.DataFrame:
    """The highest speed (m/s) held for each duration, over all the given activities."""
    rows = []
    for label, seconds in BEST_SPEED_DURATIONS.items():
        column = f"best_speed_{seconds}s"
        if column in activities.columns:
            best = activities[column].drop_nulls().max()
            rows.append({"duration": label, "seconds": seconds,
                         "speed_mps": float(best) if best is not None else None})
    return pl.DataFrame(rows, schema={"duration": pl.String, "seconds": pl.Int64,
                                      "speed_mps": pl.Float64})


# ── Elevation ────────────────────────────────────────────────────────────────


def elevation_both(activities: pl.DataFrame, granularity: str) -> pl.DataFrame:
    """Per period: total gain from Garmin and from the terrain model, and metres per km of each."""
    if activities.height == 0:
        return pl.DataFrame(schema={"period": pl.Date, "garmin_m": pl.Float64,
                                    "terrain_m": pl.Float64, "km": pl.Float64,
                                    "garmin_m_per_km": pl.Float64, "terrain_m_per_km": pl.Float64})
    frame = activities.with_columns(period_start(granularity).alias("period")).group_by(
        "period").agg(
        elevation_expr("Garmin").sum().alias("garmin_m"),
        elevation_expr("Terrain model").sum().alias("terrain_m"),
        (pl.col("distance_m").fill_null(0).sum() / 1000).alias("km"),
    ).sort("period")
    return frame.with_columns(
        pl.when(pl.col("km") > 0).then(pl.col("garmin_m") / pl.col("km")).alias("garmin_m_per_km"),
        pl.when(pl.col("km") > 0).then(pl.col("terrain_m") / pl.col("km")).alias("terrain_m_per_km"),
    )


def terrain_coverage(activities: pl.DataFrame) -> tuple[int, int]:
    """(activities with terrain elevation, all activities)."""
    return activities.filter(pl.col("terrain_status") == "ok").height, activities.height


# ── VO2 max ──────────────────────────────────────────────────────────────────


def vo2max(daily: pl.DataFrame, start: date, end: date) -> pl.DataFrame:
    columns = [c for c in ("vo2max_running", "vo2max_cycling") if c in daily.columns]
    if not columns:
        return pl.DataFrame(schema={"date": pl.Date})
    return daily.select("date", *columns).filter(
        pl.col("date").is_between(start, end) & pl.any_horizontal(pl.col(columns).is_not_null())
    ).sort("date")
