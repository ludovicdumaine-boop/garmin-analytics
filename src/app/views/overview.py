"""Overview: today's load, data freshness, this week against last week, the last 90 days."""

from __future__ import annotations

from datetime import date, datetime, timezone

import polars as pl
import streamlit as st

from dashboard_core import access, charts
from dashboard_core import formatting as fmt
from dashboard_core import overview_logic as logic
from dashboard_core import recovery_logic as recovery

access.require_backend()
tables, load_seconds = access.load_tables()
status = access.sync_status()
today = date.today()

st.header("Overview")

# ── Today ────────────────────────────────────────────────────────────────────
latest = logic.latest_load(tables["training_load"])
if latest is None:
    st.info("No training load yet. It appears once activities have been processed.")
else:
    acwr = latest["acwr"]
    columns = st.columns(4)
    columns[0].metric("Acute load (7 days)", f"{latest['acute']:.0f}")
    columns[1].metric("Chronic load (28 days)", f"{latest['chronic']:.0f}")
    columns[2].metric(
        "ACWR",
        fmt.DASH if acwr is None else f"{acwr:.2f}",
        help="Acute load divided by chronic load. 0.8 to 1.3 is a commonly cited reference "
        "band (Gabbett 2016). It is indicative, not a diagnosis.",
    )
    columns[3].metric(
        "Form",
        f"{latest['form']:+.0f}",
        help="Chronic minus acute load. Positive means fresher, negative means more tired.",
    )

    band = {
        "within": "within the 0.8–1.3 reference band",
        "below": "below the 0.8–1.3 reference band (load is falling or low)",
        "above": "above the 0.8–1.3 reference band (load is rising fast)",
        "unknown": "not available yet (it needs 28 days of history)",
    }[logic.acwr_status(acwr)]
    st.caption(f"As of {latest['date']}. ACWR is {band}. Load is TRIMP (all sports).")

    with_trimp, total = logic.recent_coverage(tables["training_load"], latest["date"])
    if total and with_trimp / total < 0.7:
        st.warning(
            f"Load is based on {with_trimp} of {total} activities in the last 28 days. "
            "The others have no heart-rate data, so these figures understate your training."
        )

    # One line from the Recommendations page (sport does not matter here, so no corrections needed).
    advice = recovery.today(tables["training_load"], tables["daily_metrics"], tables["activities"],
                            datetime.now(tz=timezone.utc))
    st.caption(f"Recovery status: **{recovery.STATUS_TEXT[advice['assessment'].status]}**. "
               f"Next session: **{advice['recommendation'].headline.lower()}** (advisory; see "
               "Recommendations).")

# ── Freshness ────────────────────────────────────────────────────────────────
freshness = logic.sync_freshness(status, datetime.now(tz=timezone.utc))
newest = tables["activities"]["start_date_local"].max()
columns = st.columns(3)
columns[0].metric("Latest activity", str(newest) if newest else fmt.DASH)
sync_text = fmt.format_age(freshness["ingestion_age_h"])
if freshness["ingestion_error"]:
    sync_text = f"Failed, {sync_text}"
columns[1].metric("Last sync run", sync_text)
columns[2].metric("Last processing run", fmt.format_age(freshness["processing_age_h"]))
if freshness["ingestion_error"]:
    st.error(
        f"The last sync failed: {freshness['ingestion_error']} "
        "Your data is up to date as of the last successful sync."
    )
elif freshness["stale"]:
    st.warning("The last sync is more than 36 hours old. Check the Sync page.")

# ── This week against last week ─────────────────────────────────────────────
st.subheader("This week so far, against last week")
comparison = logic.week_comparison(tables["volume"], today)
total_row = comparison[0]


def delta(metric: str) -> str | None:
    return fmt.format_delta(fmt.pct_change(total_row["this"][metric], total_row["last"][metric]))


columns = st.columns(4)
columns[0].metric("Activities", f"{total_row['this']['count']:.0f}", delta("count"))
columns[1].metric("Distance", fmt.format_km(total_row["this"]["distance_m"]), delta("distance_m"))
columns[2].metric(
    "Duration", fmt.format_duration(total_row["this"]["duration_s"]), delta("duration_s")
)
columns[3].metric(
    "Elevation gain",
    f"{total_row['this']['elevation_gain_m']:.0f} m",
    delta("elevation_gain_m"),
)

st.dataframe(
    pl.DataFrame(
        [
            {
                "Sport": fmt.SPORT_LABELS[row["sport"]],
                "Activities": f"{row['this']['count']:.0f}",
                "Distance": fmt.format_km(row["this"]["distance_m"]),
                "Duration": fmt.format_duration(row["this"]["duration_s"]),
                "Elevation": f"{row['this']['elevation_gain_m']:.0f} m",
                "Distance last week": fmt.format_km(row["last"]["distance_m"]),
            }
            for row in comparison
        ]
    ),
    hide_index=True,
    use_container_width=True,
)

# ── Last 90 days ─────────────────────────────────────────────────────────────
st.subheader("Last 90 days")
series = logic.load_series(tables["training_load"], latest["date"] if latest else today)
if series.height:
    st.plotly_chart(charts.load_chart(series), use_container_width=True)
else:
    st.info("No training load in the last 90 days.")

# ── Footer ───────────────────────────────────────────────────────────────────
st.caption(f"Data loaded from AWS in {load_seconds:.1f} s and kept in memory for 15 minutes.")
if st.button("Refresh data"):
    st.cache_data.clear()
    st.rerun()
