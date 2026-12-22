"""Settings: heart-rate zones, values used for load, intensity thresholds; recompute status."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

import polars as pl
import streamlit as st

from dashboard_core import access
from dashboard_core import settings_logic as logic

access.require_backend()
stored = access.settings()
current = logic.with_defaults(stored)

st.header("Settings")
st.caption("Saving starts a full recompute in AWS: every activity is processed again with the new "
           "settings. It runs in 15-minute steps and can take an hour; the dashboard keeps working.")

# ── Heart-rate zones ─────────────────────────────────────────────────────────
st.subheader("Heart-rate zones")
mode = st.radio(
    "Zone time comes from", list(logic.ZONE_MODE_LABELS), format_func=logic.ZONE_MODE_LABELS.get,
    index=list(logic.ZONE_MODE_LABELS).index(current["zone_mode"]),
    help="Garmin's figures use whatever zones the watch held when the activity was recorded. "
    "Your zones are applied to the heart-rate samples of every activity, so all are classified "
    "the same way. Activities without heart-rate samples keep Garmin's figures.",
)
floors = list(current["custom_floors"])
if mode == "custom":
    with st.expander("Fill the zones from a lactate threshold heart rate (Friel)"):
        lthr = st.number_input("Lactate threshold HR (bpm)", 120, 210, value=164, step=1)
        st.caption("From a lab or Garmin's guided test, or a 30-minute solo time trial: the "
                   "average HR of its last 20 minutes. Zones: 2 from 85 %, 3 from 90 %, 4 from "
                   "95 %, 5 from 100 % of it.")
        if st.button("Use these zones"):
            st.session_state["zone_floors"] = logic.floors_from_lthr(int(lthr))
            st.rerun()
    floors = list(st.session_state.get("zone_floors", floors))
    columns = st.columns(5)
    floors = [
        int(columns[i].number_input(f"Zone {i + 1} from", 60, 220, value=int(floors[i]), step=1,
                                    key=f"floor_{i}_{floors[i]}"))
        for i in range(5)
    ]
    sports = st.radio("Use my zones for", list(logic.CUSTOM_SPORTS_LABELS),
                      format_func=logic.CUSTOM_SPORTS_LABELS.get, horizontal=True,
                      index=list(logic.CUSTOM_SPORTS_LABELS).index(current["custom_sports"]))
    st.caption(logic.describe_zones(floors))
else:
    sports = current["custom_sports"]

# ── Load ─────────────────────────────────────────────────────────────────────
st.subheader("Values used for training load (TRIMP)")
columns = st.columns(2)
hr_max = columns[0].number_input("Maximum HR (bpm)", 120, 230, value=current["hr_max"],
                                 placeholder="Garmin's setting", step=1,
                                 help="Empty: the maximum from Garmin's zone settings.")
hr_rest = columns[1].number_input("Resting HR (bpm)", 30, 100, value=current["hr_rest"],
                                  placeholder="Garmin's daily values", step=1,
                                  help="Empty: Garmin's resting HR of the day, or the nearest median.")

# ── Intensity ────────────────────────────────────────────────────────────────
st.subheader("Easy, moderate and hard")
columns = st.columns(3)
hard_share = columns[0].number_input("Hard: share in zones 4–5 at least (%)", 1, 100,
                                     value=int(round(current["hard_share_z45"] * 100)))
hard_min = columns[1].number_input("Hard: or minutes in zone 5 at least", 1, 120,
                                   value=int(round(current["hard_min_z5_s"] / 60)))
easy_share = columns[2].number_input("Easy: share below zone 3 at least (%)", 1, 100,
                                     value=int(round(current["easy_share_below_z3"] * 100)))

values: dict[str, Any] = {
    "zone_mode": mode, "custom_floors": floors, "custom_sports": sports,
    "hr_max": None if hr_max is None else int(hr_max),
    "hr_rest": None if hr_rest is None else int(hr_rest),
    "hard_share_z45": hard_share / 100, "hard_min_z5_s": hard_min * 60,
    "easy_share_below_z3": easy_share / 100,
}
problems = logic.validate(values)
for problem in problems:
    st.error(problem)
changed = logic.differs(values, current)
if st.button("Save and recompute", type="primary", disabled=bool(problems) or not changed):
    access.save_settings(values)
    st.session_state.pop("zone_floors", None)
    st.session_state["settings_saved"] = True
    st.rerun()
if st.session_state.pop("settings_saved", False):
    st.success("Saved. The recompute has started in AWS.")
elif not changed:
    st.caption("No change to save.")

# ── Status ───────────────────────────────────────────────────────────────────
st.subheader("Recompute status")
status = access.sync_status()
st.write(logic.recompute_status(stored.get("updated_at"), status.get("processing"),
                                datetime.now(tz=timezone.utc)))
if st.button("Refresh data", help="Reload the prepared tables once the recompute has finished."):
    st.cache_data.clear()
    st.rerun()

st.subheader("Activities that failed validation")
failed = status.get("failed_activities") or []
if failed:
    st.dataframe(pl.DataFrame([{"Activity": f["sk"], "Reason": f.get("reason", ""),
                                "When": f.get("recorded_at", "")} for f in failed]),
                 hide_index=True, use_container_width=True)
else:
    st.caption("None.")

st.subheader("Fixed in Terraform")
st.caption("Daily sync at 03:00 (Europe/Paris), terrain model zoom 14 with 5-sample smoothing and "
           "a 3 m minimum climb, TRIMP coefficients for men. Change them in "
           "infra/ and run terraform apply.")
