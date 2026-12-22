"""Sync: status of ingestion, processing and compaction, and the 'Sync now' button."""

from __future__ import annotations

import time
from typing import Any

import polars as pl
import streamlit as st

from dashboard_core import access

REQUEST_COOLDOWN_SECONDS = 60

access.require_backend()
status = access.sync_status()

st.header("Sync")


def show(title: str, record: dict[str, Any] | None, fields: dict[str, str]) -> None:
    """One status block: a heading and the chosen fields of a DynamoDB record."""
    st.subheader(title)
    if not record:
        st.caption("Nothing recorded yet.")
        return
    st.caption(f"Recorded {record.get('recorded_at', 'at an unknown time')}")
    for key, label in fields.items():
        if key in record:
            st.write(f"**{label}:** {record[key]}")


columns = st.columns(3)
with columns[0]:
    show(
        "Garmin sync",
        status["ingestion"],
        {
            "mode": "Mode",
            "activities_fetched": "Activities downloaded",
            "failed": "Failed",
            "success": "Succeeded",
            "error_message": "Error",
        },
    )
    if status["ingestion"] is None:
        st.caption("This record appears after the next sync run.")
with columns[1]:
    show(
        "Processing",
        status["processing"],
        {
            "mode": "Mode",
            "processed": "Activities processed",
            "remaining": "Remaining",
            "failed": "Failed validation",
            "aggregates_rebuilt": "Aggregates rebuilt",
        },
    )
with columns[2]:
    show("Weekly maintenance", status["compaction"], {"tables": "Tables maintained"})

failed = status["failed_activities"]
st.subheader("Activities that failed validation")
if failed:
    st.dataframe(
        pl.DataFrame(
            [
                {"Activity": item["sk"], "Reason": item.get("reason", ""),
                 "When": item.get("recorded_at", "")}
                for item in failed
            ]
        ),
        hide_index=True,
        use_container_width=True,
    )
else:
    st.caption("None.")

# ── Sync now ─────────────────────────────────────────────────────────────────
st.subheader("Sync now")
st.caption(
    "Asks AWS to fetch new activities from Garmin. When it finishes, processing starts by "
    "itself. If a sync is already running, the new request stops immediately."
)

last_request = st.session_state.get("last_sync_request", 0.0)
waiting = time.time() - last_request < REQUEST_COOLDOWN_SECONDS

if st.button("Sync now", type="primary", disabled=waiting):
    request_id = access.request_sync()
    st.session_state["last_sync_request"] = time.time()
    st.success(
        f"Sync requested (request {request_id[:8]}). Give it a few minutes, then refresh this page."
    )
elif waiting:
    st.info("A sync was requested a moment ago. Refresh this page in a few minutes.")

st.button("Refresh status")
