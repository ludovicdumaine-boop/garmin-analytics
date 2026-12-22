"""Recommendations: today's recovery status, the suggested next session, and the week's balance."""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone

import polars as pl
import streamlit as st

from dashboard_core import access, charts
from dashboard_core import formatting as fmt
from dashboard_core import recovery_logic as logic

access.require_backend()
tables, _ = access.load_tables()
activities = access.corrected_activities()
now = datetime.now(tz=timezone.utc)
result = logic.today(tables["training_load"], tables["daily_metrics"], activities, now)

st.header("Recommendations")
st.caption("Advisory only, based on simple published rules (no machine learning). "
           "Listen to your body first.")

# ── Status and recommendation ───────────────────────────────────────────────
assessment, recommendation = result["assessment"], result["recommendation"]
columns = st.columns(2)
columns[0].metric("Recovery status", logic.STATUS_TEXT[assessment.status])
columns[1].metric("Next session", recommendation.headline)
show = {"rest": st.error, "easy": st.warning, "moderate": st.info, "hard": st.success}
show[recommendation.intensity](f"**{recommendation.headline}.** Rule: {recommendation.rule}")
for note in recommendation.notes:
    st.caption(note)
for warning in result["warnings"]:
    st.warning(warning)

# ── What the status is based on ─────────────────────────────────────────────
st.subheader("Based on")
load, rhr = result["load"], result["rhr"]
columns = st.columns(4)
columns[0].metric("ACWR", fmt.DASH if not load or load.get("acwr") is None else f"{load['acwr']:.2f}")
columns[1].metric("Form", fmt.DASH if not load else f"{load['form']:+.0f}")
columns[2].metric(
    "Resting HR", fmt.DASH if rhr.value is None else f"{rhr.value:.0f} bpm",
    None if rhr.delta is None else f"{rhr.delta:+.0f} bpm vs baseline", delta_color="inverse",
)
hours = result["hours_since_hard"]
columns[3].metric("Last hard session",
                  fmt.DASH if hours is None else fmt.format_age(hours))
for reason in assessment.reasons:
    st.caption(reason)
if rhr.value is None:
    st.caption("No resting HR in the last 3 days, so the status uses load only.")
elif rhr.baseline is None:
    st.caption(f"Resting HR baseline needs {logic.RHR_MIN_VALUES} values in 28 days "
               f"(found {rhr.values_in_baseline}), so the status uses load only.")
if load:
    st.caption(f"Load as of {load['date']} (all sports, TRIMP). HRV is not available from your watch.")

with st.expander("The rules"):
    st.markdown(
        "**Status** (first match): high risk if ACWR > 1.5, or ACWR > 1.3 with resting HR ≥ 5 bpm "
        "above its 28-day median; fatigued if ACWR > 1.3, form below −20 % of chronic load, or "
        "resting HR raised; fresh if ACWR < 0.8; normal otherwise.\n\n"
        "**Next session** (first match): high risk → rest; fatigued → easy; last hard session "
        "< 48 h ago → easy; fresh and > 3 days since a hard session → hard possible (not when "
        "fewer than 60 % of recent activities have heart rate); fewer than 80 % easy sessions in "
        "28 days → easy; otherwise moderate or easy.\n\n"
        "Sources: the 0.8–1.3 ACWR band (Gabbett 2016, Br J Sports Med 50:273); the 80/20 "
        "intensity distribution (Seiler 2010, Int J Sports Physiol Perform 5:276)."
    )

# ── Weekly balance ───────────────────────────────────────────────────────────
st.subheader("Intensity balance, last 28 days")
mix = result["balance"]
if mix.height == 0:
    st.info("No activity in the last 28 days.")
else:
    st.dataframe(
        pl.DataFrame([
            {"Sport": fmt.SPORT_LABELS.get(r["sport_group"], r["sport_group"]),
             "Easy": r["easy"], "Moderate": r["moderate"], "Hard": r["hard"],
             "No heart rate": r["unknown"],
             "Easy share": fmt.DASH if r["easy_share"] is None else f"{r['easy_share']:.0%}",
             "Against 80/20": fmt.DASH if r["easy_share"] is None else (
                 "on target" if r["easy_share"] >= logic.EASY_TARGET_SHARE else "too few easy")}
            for r in mix.to_dicts()
        ]),
        hide_index=True, use_container_width=True,
    )
    st.caption("The easy share counts only sessions with heart rate. The 80/20 guideline: about "
               "80 % of sessions easy, 20 % moderate or hard.")

# ── Recovery after hard sessions ────────────────────────────────────────────
st.subheader("Resting HR the day after hard sessions")
after = logic.rhr_after_hard(activities, tables["daily_metrics"], date.today() - timedelta(days=365))
if after.height >= 5:
    st.plotly_chart(charts.bar_chart(after, "date", "delta_bpm", y_title="bpm above baseline",
                                     height=280), use_container_width=True)
    st.caption(f"{after.height} hard sessions in the last 12 months with a resting HR the next day. "
               "Values well above zero suggest those sessions took longer to recover from.")
else:
    st.caption("Not enough resting HR values after hard sessions in the last 12 months to show "
               "a pattern.")
