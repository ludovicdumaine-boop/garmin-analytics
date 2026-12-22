"""Trends: volume, intensity, load, heart rate, pace and speed, elevation and VO2 max over time."""

from __future__ import annotations

from datetime import date

import polars as pl
import streamlit as st

from dashboard_core import access, charts
from dashboard_core import formatting as fmt
from dashboard_core import trends_logic as logic
from dashboard_core.overview_logic import ACWR_HIGH, ACWR_LOW

access.require_backend()
tables, _ = access.load_tables()
activities = logic.usable(access.corrected_activities())  # Sport corrections applied.
today = date.today()

st.header("Trends")
if activities.height == 0:
    st.info("No activities yet. Trends appear after the first sync and processing run.")
    st.stop()

# ── Controls ─────────────────────────────────────────────────────────────────
first_day = activities["start_date_local"].min()
present = set(activities["sport_group"].to_list())
sports = ["all"] + [s for s in fmt.SPORT_LABELS if s != "all" and s in present]

columns = st.columns([1.2, 1.2, 1, 1.4])
sport = columns[0].selectbox("Sport", sports, format_func=fmt.SPORT_LABELS.get)
window_options = [*logic.WINDOWS, "Custom"]
window = columns[1].selectbox("Window", window_options,
                              index=window_options.index(logic.DEFAULT_WINDOW))
granularity = columns[2].radio("Per", ["Week", "Month"], index=1, horizontal=True)
source = columns[3].radio("Elevation from", ["Terrain model", "Garmin"], horizontal=True,
                          help="Terrain model: the ground height under the GPS track. Activities "
                          "without GPS use Garmin's figure.")
if window == "Custom":
    chosen = st.date_input("Dates", value=(max(first_day, date(today.year, 1, 1)), today),
                           min_value=first_day, max_value=today)
    start, end = chosen if isinstance(chosen, tuple) and len(chosen) == 2 else (first_day, today)
else:
    start, end = logic.window_bounds(window, today, first_day)

selected = logic.select(activities, sport, start, end)
st.caption(f"{selected.height} activities from {start} to {end}"
           f"{'' if sport == 'all' else ' (' + fmt.SPORT_LABELS[sport] + ')'}.")
if selected.height == 0:
    st.info("No activity in this window. Choose a longer window or another sport.")
    st.stop()

with_hr, total = logic.hr_coverage(selected)
hr_note = (f"Based on the {with_hr} of {total} activities that have heart-rate data."
           if with_hr < total else "All activities in the window have heart-rate data.")

tabs = st.tabs(["Volume", "Intensity", "Load", "Heart rate", "Pace and speed", "Elevation",
                "VO2 max"])

# ── Volume ───────────────────────────────────────────────────────────────────
with tabs[0]:
    volume = logic.volume(selected, granularity, source)
    metric_label = st.radio("Show", list(logic.METRICS), horizontal=True, key="volume_metric")
    metric = logic.METRICS[metric_label]
    st.plotly_chart(
        charts.bar_chart(volume, "period", metric, series="sport_group", labels=fmt.SPORT_LABELS,
                         y_title=metric_label, order=list(fmt.SPORT_LABELS)),
        use_container_width=True,
    )

    totals = logic.period_totals(volume)
    if totals.height >= 2:
        latest, previous = totals.row(-1, named=True), totals.row(-2, named=True)
        unit = "week" if granularity == "Week" else "month"
        st.markdown(f"**Latest {unit} ({latest['period']}) against the one before**")
        columns = st.columns(4)
        columns[0].metric("Distance", f"{latest['distance_km']:.1f} km",
                          fmt.format_delta(fmt.pct_change(latest["distance_km"], previous["distance_km"])))
        columns[1].metric("Duration", fmt.format_duration(latest["duration_h"] * 3600),
                          fmt.format_delta(fmt.pct_change(latest["duration_h"], previous["duration_h"])))
        columns[2].metric("Elevation gain", f"{latest['elevation_m']:.0f} m",
                          fmt.format_delta(fmt.pct_change(latest["elevation_m"], previous["elevation_m"])))
        columns[3].metric("Activities", f"{latest['count']:.0f}",
                          fmt.format_delta(fmt.pct_change(latest["count"], previous["count"])))
        st.caption("The latest period may still be in progress.")

    st.subheader("Rolling distance")
    rolling = logic.rolling_volume(selected, start, end)
    st.plotly_chart(
        charts.line_chart(rolling["date"].to_list(), [
            {"name": "Last 7 days", "y": rolling["km_7d"].to_list()},
            {"name": "Last 28 days", "y": rolling["km_28d"].to_list()},
        ], y_title="km"),
        use_container_width=True,
    )

    st.subheader("Year over year")
    sport_all_time = logic.select(activities, sport, first_day, today)
    yoy = logic.year_over_year(sport_all_time)
    years = sorted(set(yoy["year"].to_list()))
    months = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]
    traces = []
    for year in years:
        by_month = {r["month"]: r["distance_km"] for r in yoy.filter(pl.col("year") == year).to_dicts()}
        traces.append({"name": str(year), "x": months, "mode": "lines+markers",
                       "y": [by_month.get(m) for m in range(1, 13)]})
    st.plotly_chart(charts.line_chart(months, traces, y_title="km per month"),
                    use_container_width=True)
    st.caption("Distance per calendar month over the last five years (ignores the window).")

# ── Intensity ────────────────────────────────────────────────────────────────
with tabs[1]:
    st.subheader("Easy, moderate and hard sessions")
    shares = logic.intensity_shares(selected, granularity)
    if shares.height:
        st.plotly_chart(
            charts.bar_chart(shares, "period", "share", series="intensity_class",
                             y_title="Share of sessions", percent=True,
                             order=list(logic.INTENSITY_ORDER),
                             labels={k: k.capitalize() for k in logic.INTENSITY_ORDER}),
            use_container_width=True,
        )
    else:
        st.info("No activity in this window has heart-rate data.")
    st.subheader("Time in heart-rate zones")
    zones = logic.zone_hours(selected, granularity)
    if zones.height and zones["hours"].sum() > 0:
        st.plotly_chart(charts.bar_chart(zones, "period", "hours", series="zone",
                                         y_title="Hours", order=list(logic.ZONE_NAMES)),
                        use_container_width=True)
    st.caption(f"{hr_note} Hard: at least 15% of the time in zones 4–5 or 10 min in zone 5. "
               "Easy: at least 80% below zone 3.")

# ── Load ─────────────────────────────────────────────────────────────────────
with tabs[2]:
    load = logic.load_series(tables["training_load"], sport, start, end)
    if load.height == 0:
        st.info("No training load for this sport in the window.")
    else:
        dates = load["date"].to_list()
        st.plotly_chart(charts.line_chart(dates, [
            {"name": "Acute (7 d)", "y": load["acute"].to_list()},
            {"name": "Chronic (28 d)", "y": load["chronic"].to_list()},
            {"name": "Form (chronic − acute)", "y": load["form"].to_list(), "dash": "dot"},
        ], y_title="TRIMP"), use_container_width=True)
        st.plotly_chart(charts.line_chart(dates, [{"name": "ACWR", "y": load["acwr"].to_list()}],
                                          y_title="ACWR", band=(ACWR_LOW, ACWR_HIGH), height=260),
                        use_container_width=True)
        st.caption("The shaded band is the commonly cited 0.8–1.3 range (Gabbett 2016). "
                   "It is indicative, not a diagnosis.")
    coverage = logic.trimp_coverage(selected, granularity)
    st.subheader("Activities that count towards load")
    st.plotly_chart(charts.bar_chart(coverage, "period", "share", y_title="Share with TRIMP",
                                     percent=True, height=240), use_container_width=True)
    st.caption("Load is TRIMP, which needs heart rate. Periods with a low share understate "
               "your training and are not comparable with the others.")

# ── Heart rate ───────────────────────────────────────────────────────────────
with tabs[3]:
    st.subheader("Resting heart rate")
    resting = logic.resting_hr(tables["daily_metrics"], start, end)
    if resting.height:
        dates = resting["date"].to_list()
        st.plotly_chart(charts.line_chart(dates, [
            {"name": "Daily", "y": resting["resting_hr"].to_list(), "mode": "markers"},
            {"name": "7-day average", "y": resting["rolling_7d"].to_list()},
        ], y_title="bpm"), use_container_width=True)
        st.caption(f"Garmin's resting HR on {resting.height} days of this window. "
                   "Days without a value are left as gaps.")
    else:
        st.info("Garmin has no resting heart rate for this window.")
    st.subheader("Average heart rate of the activities")
    average = logic.average_hr(selected, granularity)
    if average.height:
        traces = [
            {"name": fmt.SPORT_LABELS.get(group, group),
             "x": average.filter(pl.col("sport_group") == group)["period"].to_list(),
             "y": average.filter(pl.col("sport_group") == group)["avg_hr"].to_list(),
             "mode": "lines+markers", "connectgaps": True}
            for group in [s for s in fmt.SPORT_LABELS if s in set(average["sport_group"].to_list())]
        ]
        st.plotly_chart(charts.line_chart([], traces, y_title="bpm"), use_container_width=True)
        st.caption(hr_note)

# ── Pace and speed ───────────────────────────────────────────────────────────
with tabs[4]:
    shown = False
    if sport in ("all", "running"):
        paces, dropped = logic.running_best_paces(selected, granularity)
        if paces.height:
            shown = True
            st.subheader("Running: best pace per period")
            traces = [
                {"name": label, "x": paces.filter(pl.col("distance") == label)["period"].to_list(),
                 "y": paces.filter(pl.col("distance") == label)["pace_min_km"].to_list(),
                 "mode": "lines+markers", "connectgaps": True}
                for label in logic.RUN_BEST if label in set(paces["distance"].to_list())
            ]
            st.plotly_chart(charts.line_chart([], traces, y_title="min/km", pace=True),
                            use_container_width=True)
            note = "The fastest effort over each distance found inside any run of the period."
            if dropped:
                note += (f" {dropped} efforts faster than 2:30 /km were left out as not plausible "
                         "for running (probably mis-tagged rides; P4 will let you correct them).")
            st.caption(note)
    if sport in ("all", "cycling", "mountain_biking"):
        rides = (("cycling", "mountain_biking") if sport == "all" else (sport,))
        speed = logic.average_speed(selected, granularity, rides)
        if speed.height:
            shown = True
            st.subheader("Rides: average speed")
            traces = [
                {"name": fmt.SPORT_LABELS[group],
                 "x": speed.filter(pl.col("sport_group") == group)["period"].to_list(),
                 "y": speed.filter(pl.col("sport_group") == group)["speed_kmh"].to_list(),
                 "mode": "lines+markers", "connectgaps": True}
                for group in rides if group in set(speed["sport_group"].to_list())
            ]
            st.plotly_chart(charts.line_chart([], traces, y_title="km/h"), use_container_width=True)
            st.caption("The median of the activities' average speed in each period.")
    if sport in ("all", "hiking"):
        hiking = logic.hiking_paces(selected, granularity)
        if hiking.height:
            shown = True
            st.subheader("Hiking: moving and elapsed pace")
            st.plotly_chart(charts.line_chart(hiking["period"].to_list(), [
                {"name": "Moving time", "y": hiking["moving"].to_list(), "mode": "lines+markers"},
                {"name": "Elapsed time (with stops)", "y": hiking["elapsed"].to_list(),
                 "mode": "lines+markers"},
            ], y_title="min/km", pace=True), use_container_width=True)
    if sport != "all":
        curve = logic.best_speed_curve(selected)
        everything = logic.best_speed_curve(logic.select(activities, sport, first_day, today))
        if curve["speed_mps"].drop_nulls().len():
            shown = True
            st.subheader("Best effort curve")
            pace = sport in ("running", "hiking")

            def convert(values: list[float | None]) -> list[float | None]:
                if pace:
                    return [None if v is None or v <= 0 else 1000 / v / 60 for v in values]
                return [None if v is None else v * 3.6 for v in values]

            labels = curve["duration"].to_list()
            st.plotly_chart(charts.line_chart(labels, [
                {"name": "This window", "y": convert(curve["speed_mps"].to_list()),
                 "mode": "lines+markers"},
                {"name": "All time", "y": convert(everything["speed_mps"].to_list()),
                 "mode": "lines+markers", "dash": "dot"},
            ], y_title="min/km" if pace else "km/h", pace=pace), use_container_width=True)
            st.caption("The best average held for each duration in any single activity.")
    if not shown:
        st.info("No pace or speed data for this sport in the window.")

# ── Elevation ────────────────────────────────────────────────────────────────
with tabs[5]:
    both = logic.elevation_both(selected, granularity)
    long = pl.concat([
        both.select("period", pl.lit("Garmin").alias("source"), pl.col("garmin_m").alias("m")),
        both.select("period", pl.lit("Terrain model").alias("source"), pl.col("terrain_m").alias("m")),
    ])
    st.subheader("Elevation gain: Garmin and terrain model")
    st.plotly_chart(charts.bar_chart(long, "period", "m", series="source", barmode="group",
                                     y_title="m", order=["Garmin", "Terrain model"]),
                    use_container_width=True)
    st.subheader("Gain per kilometre")
    st.plotly_chart(charts.line_chart(both["period"].to_list(), [
        {"name": "Garmin", "y": both["garmin_m_per_km"].to_list(), "mode": "lines+markers"},
        {"name": "Terrain model", "y": both["terrain_m_per_km"].to_list(), "mode": "lines+markers"},
    ], y_title="m per km"), use_container_width=True)
    with_terrain, all_count = logic.terrain_coverage(selected)
    st.caption(f"Terrain elevation exists for {with_terrain} of {all_count} activities; the others "
               "(no GPS track) use Garmin's figure in the terrain totals. The volume tab follows "
               f"the 'Elevation from' choice (now: {source}).")

# ── VO2 max ──────────────────────────────────────────────────────────────────
with tabs[6]:
    vo2 = logic.vo2max(tables["daily_metrics"], start, end)
    traces = [
        {"name": name, "y": vo2[column].to_list(), "mode": "lines+markers", "connectgaps": True}
        for column, name in (("vo2max_running", "Running"), ("vo2max_cycling", "Cycling"))
        if column in vo2.columns and vo2[column].drop_nulls().len()
    ]
    if traces:
        st.plotly_chart(charts.line_chart(vo2["date"].to_list(), traces, y_title="ml/kg/min"),
                        use_container_width=True)
        st.caption("Garmin's VO2 max estimates, on the days Garmin updated them.")
    else:
        st.info("Garmin has no VO2 max estimate for this window.")
