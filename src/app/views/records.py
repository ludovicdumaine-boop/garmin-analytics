"""Records: personal records per sport, their history, and the activity corrections."""

from __future__ import annotations

import polars as pl
import streamlit as st

from dashboard_core import access, charts
from dashboard_core import formatting as fmt
from dashboard_core import records_logic as logic

access.require_backend()
activities = access.corrected_activities()
frame = logic.candidates(activities)

st.header("Records")
sports = logic.sports_with_records(frame)
if not sports:
    st.info("No records yet. They appear once activities have been processed.")
    st.stop()

sport = st.radio("Sport", sports, format_func=fmt.SPORT_LABELS.get, horizontal=True)
records, dropped = logic.current_records(frame, sport)
if not records:
    st.info("No records for this sport yet.")
else:
    table = pl.DataFrame([
        {
            "Record": r["label"],
            "Value": logic.format_value(r["record"], r["value"]),
            "Date": r["date"],
            "Activity": r["name"] or "Unnamed",
            "Previous": logic.format_value(r["record"], r["previous"]),
            "Times set": r["times_set"],
        }
        for r in records
    ])
    event = st.dataframe(table, hide_index=True, use_container_width=True,
                         on_select="rerun", selection_mode="single-row", key=f"records_{sport}")
    chosen = list(event.selection.rows) if event is not None and hasattr(event, "selection") else []
    st.caption(
        "Records come from the best efforts found inside each activity. Elevation records use "
        "the terrain model where the activity has a GPS track, Garmin's figure otherwise. "
        "Click a row for its history."
        + (f" {dropped} running efforts faster than 2:30 /km were left out as not plausible; "
           "correct those activities to remove them for good." if dropped else "")
    )

    picked = st.selectbox("Or pick a record", range(len(records)), index=chosen[0] if chosen else None,
                          format_func=lambda i: records[i]["label"], placeholder="Choose a record")
    if picked is not None:
        current = records[picked]
        record = current["record"]
        steps = logic.history(frame, record)
        st.subheader(f"{record.label}: history")
        values = [s["value"] for s in steps]
        if record.unit == "pace":
            shown = [1000 / v / 60 for v in values]
            y_title, pace = "min/km", True
        elif record.unit == "clock":
            shown = [v / 60 for v in values]
            y_title, pace = "minutes", False
        elif record.unit == "speed":
            shown, y_title, pace = [v * 3.6 for v in values], "km/h", False
        elif record.unit == "km":
            shown, y_title, pace = [v / 1000 for v in values], "km", False
        else:
            shown, y_title, pace = values, "m", False
        figure = charts.line_chart([s["date"] for s in steps], [
            {"name": record.label, "y": shown, "mode": "lines+markers"}], y_title=y_title, pace=pace)
        figure.update_traces(line_shape="hv")
        st.plotly_chart(figure, use_container_width=True, key=f"history_{record.key}")
        st.dataframe(pl.DataFrame([
            {"Date": s["date"], "Value": logic.format_value(record, s["value"]),
             "Previous": logic.format_value(record, s["previous"]), "Activity": s["name"] or "Unnamed"}
            for s in reversed(steps)
        ]), hide_index=True, use_container_width=True)
        columns = st.columns(2)
        if columns[0].button("Open the record activity", key=f"open_{record.key}"):
            st.session_state["open_activity_id"] = current["activity_id"]
            st.switch_page("views/activities.py")
        if columns[1].button("Leave this activity out of the records", key=f"exclude_{record.key}"):
            existing = next((o for o in access.overrides()
                             if o["activity_id"] == current["activity_id"]), {})
            access.save_override(current["activity_id"], True, existing.get("sport_group"),
                                 existing.get("note") or "Excluded from the Records page")
            st.rerun()

# ── Corrections ──────────────────────────────────────────────────────────────
st.subheader("Corrected activities")
corrections = access.overrides()
if not corrections:
    st.caption("None yet. Open an activity and use 'Correct this activity'.")
else:
    names = dict(zip(activities["activity_id"].to_list(), activities["name"].to_list(), strict=True))
    dates = dict(zip(activities["activity_id"].to_list(),
                     activities["start_date_local"].to_list(), strict=True))
    for item in sorted(corrections, key=lambda o: str(dates.get(o["activity_id"], "")), reverse=True):
        activity_id = item["activity_id"]
        parts = []
        if item["sport_group"]:
            parts.append(f"counted as {fmt.SPORT_LABELS.get(item['sport_group'], item['sport_group'])}")
        if item["exclude_from_records"]:
            parts.append("left out of the records")
        columns = st.columns([4, 1])
        columns[0].markdown(
            f"**{dates.get(activity_id, '')} · {names.get(activity_id) or activity_id}**: "
            f"{', '.join(parts)}" + (f". _{item['note']}_" if item["note"] else "")
        )
        if columns[1].button("Remove", key=f"remove_{activity_id}"):
            access.delete_override(activity_id)
            st.rerun()
