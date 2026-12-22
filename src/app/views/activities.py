"""Activities: a filterable list, and the detail of one activity."""

from __future__ import annotations

from typing import Any

import polars as pl
import streamlit as st

from dashboard_core import access, charts
from dashboard_core import activity_logic as logic
from dashboard_core import formatting as fmt

access.require_backend()
activities: pl.DataFrame = access.corrected_activities()  # Sport corrections applied.

st.header("Activities")

if activities.height == 0:
    st.info("No activities yet. They appear after the first sync and processing run.")
    st.stop()

# ── Filters ──────────────────────────────────────────────────────────────────
present_sports = [s for s in fmt.SPORT_LABELS if s != "all" and s in set(activities["sport_group"])]
intensities = sorted(activities["intensity_class"].drop_nulls().unique().to_list())
first_day = activities["start_date_local"].min()
last_day = activities["start_date_local"].max()

with st.expander("Filters", expanded=True):
    left, middle, right = st.columns(3)
    sports = left.multiselect("Sport", present_sports, format_func=fmt.SPORT_LABELS.get)
    chosen = middle.date_input("Dates", value=(first_day, last_day), min_value=first_day,
                               max_value=last_day)
    name_query = right.text_input("Name contains")
    left, middle, right = st.columns(3)
    min_km = left.number_input("Minimum distance (km)", min_value=0.0, value=0.0, step=1.0)
    min_minutes = middle.number_input("Minimum duration (min)", min_value=0.0, value=0.0, step=5.0)
    chosen_intensity = right.multiselect("Intensity", intensities)

date_from, date_to = (chosen if isinstance(chosen, tuple) and len(chosen) == 2
                      else (first_day, last_day))
filtered = logic.filter_activities(
    activities, sports=sports, date_from=date_from, date_to=date_to, min_km=min_km,
    min_minutes=min_minutes, intensities=chosen_intensity, name_query=name_query,
)
st.caption(
    f"{filtered.height} of {activities.height} activities. Click a row to open it. "
    "TRIMP is empty for activities without heart-rate data."
)

# ── List ─────────────────────────────────────────────────────────────────────
selected_row: dict[str, Any] | None = None
if filtered.height:
    event = st.dataframe(
        logic.list_table(filtered), hide_index=True, use_container_width=True, height=360,
        on_select="rerun", selection_mode="single-row", key="activity_list",
    )
    rows = list(event.selection.rows) if event is not None and hasattr(event, "selection") else []
    if rows:
        selected_row = filtered.row(rows[0], named=True)

    options = filtered.head(500).to_dicts()
    picked = st.selectbox(
        "Or pick an activity", options=range(len(options)), index=None,
        format_func=lambda i: logic.activity_label(options[i]),
        placeholder="Type to search (the 500 most recent matches)",
    )
    if selected_row is None and picked is not None:
        selected_row = options[picked]
else:
    st.info("No activity matches these filters.")

# An activity opened from another page (Records) stays open until another one is picked.
opened = st.session_state.get("open_activity_id")
if selected_row is None and opened is not None:
    match = activities.filter(pl.col("activity_id") == opened)
    if match.height:
        selected_row = match.row(0, named=True)
elif selected_row is not None:
    st.session_state.pop("open_activity_id", None)

if selected_row is None:
    st.stop()

# ── Detail ───────────────────────────────────────────────────────────────────
row = selected_row
group = row.get("sport_group")
st.divider()
st.subheader(row.get("name") or "Unnamed activity")
st.caption(f"{row.get('start_date_local')} · {fmt.SPORT_LABELS.get(group or 'other', 'Other')}")

columns = st.columns(4)
columns[0].metric("Distance", fmt.format_km(row.get("distance_m")))
columns[1].metric("Duration", fmt.format_duration(row.get("duration_s")))
columns[2].metric("Elevation gain", fmt.DASH if row.get("elevation_gain_m") is None
                  else f"{row['elevation_gain_m']:.0f} m")
columns[3].metric("Average speed", logic.format_speed_for(group, row.get("avg_speed_mps")))
columns = st.columns(4)
columns[0].metric("Average HR", fmt.DASH if row.get("avg_hr") is None else f"{row['avg_hr']:.0f}")
columns[1].metric("Max HR", fmt.DASH if row.get("max_hr") is None else f"{row['max_hr']:.0f}")
columns[2].metric("TRIMP", fmt.DASH if row.get("trimp") is None else f"{row['trimp']:.0f}")
columns[3].metric("Intensity", row.get("intensity_class") or fmt.DASH)


def metres(value: Any) -> str:
    return fmt.DASH if value is None else f"{value:.0f} m"


# ── Corrections (FR-13.3) ────────────────────────────────────────────────────
recorded_sport = row.get("original_sport_group") or group
if row.get("sport_corrected"):
    st.caption(f"Sport corrected: recorded as {fmt.SPORT_LABELS.get(recorded_sport, recorded_sport)}.")
if row.get("exclude_from_records"):
    st.caption("This activity is left out of the records.")
with st.expander("Correct this activity"):
    sport_choices = [None] + [s for s in fmt.SPORT_LABELS if s not in ("all", recorded_sport)]
    current = row.get("sport_group") if row.get("sport_corrected") else None
    new_sport = st.selectbox(
        "Sport", sport_choices, index=sport_choices.index(current) if current in sport_choices else 0,
        format_func=lambda s: (f"As recorded ({fmt.SPORT_LABELS.get(recorded_sport, recorded_sport)})"
                               if s is None else fmt.SPORT_LABELS[s]),
        key=f"fix_sport_{row['activity_id']}",
    )
    exclude = st.checkbox("Leave out of the records", value=bool(row.get("exclude_from_records")),
                          key=f"fix_exclude_{row['activity_id']}")
    note = st.text_input("Note (optional)", value=row.get("correction_note") or "",
                         key=f"fix_note_{row['activity_id']}")
    if st.button("Save correction", key=f"fix_save_{row['activity_id']}"):
        if access.save_override(row["activity_id"], exclude, new_sport, note):
            st.session_state["correction_saved"] = True
        st.session_state["open_activity_id"] = row["activity_id"]
        st.rerun()
    if st.session_state.pop("correction_saved", False):
        st.success("Saved. AWS is re-processing this activity; training load and the Overview "
                   "update in a few minutes (refresh the data then).")
    st.caption("Corrections apply at once to the records, the activity list and the trends. "
               "A sport correction is also applied in AWS, so training load follows.")

has_terrain = row.get("terrain_status") == "ok"
if has_terrain:
    columns = st.columns(4)
    columns[0].metric("Gain, Garmin (reported)", metres(row.get("elevation_gain_m")),
                      help="The total in Garmin's activity summary.")
    columns[1].metric("Gain, terrain model", metres(row.get("terrain_gain_m")),
                      help="From the terrain height under each GPS point, smoothed, "
                      "counting climbs of at least 3 m.")
    columns[2].metric("Gain, Garmin samples", metres(row.get("garmin_stream_gain_m")),
                      help="Garmin's altitude samples counted with the same method as the "
                      "terrain model. Large spikes in the samples raise it.")
    columns[3].metric("Loss, terrain model", metres(row.get("terrain_loss_m")))
elif row.get("terrain_status") == "no_gps":
    st.caption("No terrain elevation: this activity has no GPS track.")
elif row.get("terrain_status") is None:
    st.caption("Terrain elevation has not been computed for this activity yet.")

stream = None
if row.get("stream_status") == "ok" and row.get("start_date_local") is not None:
    stream = access.activity_stream(row["activity_id"], row["start_date_local"])
if stream is None or stream.height == 0:
    st.info(logic.STREAM_STATUS_TEXT.get(row.get("stream_status") or "", "No samples are stored for this activity."))

# Heart-rate zones come from the metrics table, so they show even without a stream.
zones, zone_note = logic.zone_rows(row)
if zones:
    st.subheader("Time in heart-rate zones")
    st.plotly_chart(charts.zones_figure(zones), use_container_width=True)
    st.caption(zone_note)

efforts = logic.best_efforts(row)
if efforts:
    st.subheader("Best efforts")
    st.dataframe(pl.DataFrame(efforts), hide_index=True, use_container_width=True)
    st.caption("Best efforts are found inside the activity, so a fast kilometre in a long run counts.")

if stream is None or stream.height == 0:
    st.stop()

# ── Charts over time ─────────────────────────────────────────────────────────
st.subheader("During the activity")
minutes = [None if t is None else t / 60 for t in logic.column(stream, "t_offset_s")]
speed = logic.smooth(logic.column(stream, "speed_mps"))
panels: list[dict[str, Any]] = []
if any(v is not None for v in logic.column(stream, "hr")):
    panels.append({"name": "Heart rate (bpm)", "y": logic.column(stream, "hr"), "color": "#d62728"})
if any(v is not None for v in speed):
    if group in logic.PACE_SPORTS:
        panels.append({"name": "Pace (min/km)", "y": [logic.pace_minutes(v) for v in speed],
                       "color": "#1f77b4", "pace": True})
    else:
        panels.append({"name": "Speed (km/h)", "y": [None if v is None else v * 3.6 for v in speed],
                       "color": "#1f77b4"})
garmin_altitude = logic.column(stream, "altitude_m")
terrain_altitude: list[float | None] | None = None
if has_terrain and row.get("start_date_local") is not None:
    profile = access.terrain_profile(row["activity_id"], row["start_date_local"])
    # The profile has one value per stream row; ignore it if the stream was reprocessed since.
    if profile is not None and profile.height == stream.height:
        terrain_altitude = profile["terrain_altitude_m"].to_list()
align = False
if terrain_altitude is not None:
    align = st.checkbox(
        "Remove the average offset between Garmin and terrain altitude",
        help="Garmin's barometric altitude can sit tens or hundreds of metres from the terrain "
        "when it was not calibrated. Removing the average offset makes the shapes comparable.",
    )
    if align and row.get("terrain_offset_m") is not None:
        garmin_altitude = [None if v is None else v - row["terrain_offset_m"] for v in garmin_altitude]
if any(v is not None for v in garmin_altitude) or terrain_altitude is not None:
    traces = [{"name": "Garmin sensor", "y": garmin_altitude, "color": "#d62728"}]
    if terrain_altitude is not None:
        traces.append({"name": "Terrain model", "y": terrain_altitude, "color": "#2ca02c"})
    has_garmin = any(v is not None for v in garmin_altitude)
    panels.append({"name": "Elevation (m)", "y": garmin_altitude if has_garmin else terrain_altitude,
                   "traces": traces, "color": "#d62728"})

if panels:
    # Thin every panel with the same indices, so that all panels share one time axis.
    key = panels[0]["y"]
    keep = logic.sample_indices(key)
    for other in panels[1:]:
        keep = sorted(set(keep) | set(logic.sample_indices(other["y"])))
    thinned = [
        {**p, "y": [p["y"][i] for i in keep],
         **({"traces": [{**t, "y": [t["y"][i] for i in keep]} for t in p["traces"]]}
            if "traces" in p else {})}
        for p in panels
    ]
    # The key includes the activity, so a zoom on one activity is not carried over to the next.
    st.plotly_chart(charts.stream_figure([minutes[i] for i in keep], thinned),
                    use_container_width=True, key=f"streams-{row['activity_id']}")
    st.caption(
        f"Charts keep the highest and lowest value of each stretch ({len(keep)} of "
        f"{stream.height} samples shown). Pace is smoothed over {logic.SMOOTHING_SAMPLES} samples."
    )
    if terrain_altitude is not None:
        st.caption(
            "Terrain model: Mapzen Terrain Tiles (AWS Open Data), a bare-earth model with roughly "
            "10 to 30 m resolution. It follows the ground, so bridges and tunnels are not "
            f"represented. Average offset to Garmin: {fmt.DASH if row.get('terrain_offset_m') is None else format(row['terrain_offset_m'], '+.0f') + ' m'}."
        )
else:
    st.info("This activity has no heart-rate, speed or elevation samples.")

# ── Per-km splits ────────────────────────────────────────────────────────────
splits = logic.km_splits(stream)
if splits:
    st.subheader("Per-kilometre splits")
    labels = [str(s["split"]) if s["distance_m"] >= 999.5 else f"{s['split']} ({s['distance_m'] / 1000:.1f} km)"
              for s in splits]
    texts = [logic.format_speed_for(group, s["speed_mps"]).replace(" /km", "").replace(" km/h", "")
             for s in splits]
    st.plotly_chart(
        charts.splits_figure(labels, [None if s["speed_mps"] is None else s["speed_mps"] * 3.6
                                      for s in splits], texts),
        use_container_width=True,
    )
    st.dataframe(
        pl.DataFrame({
            "Kilometre": labels,
            "Time": [logic.format_clock(s["seconds"]) for s in splits],
            "Pace" if group in logic.PACE_SPORTS else "Speed":
                [logic.format_speed_for(group, s["speed_mps"]) for s in splits],
            "Avg HR": [fmt.DASH if s["avg_hr"] is None else f"{s['avg_hr']:.0f}" for s in splits],
        }),
        hide_index=True, use_container_width=True,
    )
    st.caption("Splits use the distance recorded in the file and count moving time only. "
               "Garmin's device laps are not stored.")

# ── Route ────────────────────────────────────────────────────────────────────
lats, lons = logic.route_points(stream)
if len(lats) >= 2:
    st.subheader("Route")
    street_map = st.checkbox(
        "Show street map",
        help="Loads map tiles from OpenStreetMap in your browser, which tells that service "
        "roughly where the activity took place. Off by default.",
    )
    st.plotly_chart(charts.route_figure(lats, lons, street_map), use_container_width=True,
                    key=f"route-{row['activity_id']}")
