"""What the pages call to get data. Cached in memory only, never on disk (FR-16.3).

Pages call these through the module (`access.load_tables()`), never by importing
the names, so tests can replace them.
"""

from __future__ import annotations

import time
from datetime import date
from typing import Any

import polars as pl
import streamlit as st

from garmin_analytics_datalake.backend import Backend, connect
from garmin_analytics_datalake.config import ConfigError

CACHE_SECONDS = 900


@st.cache_resource
def get_backend() -> Backend:
    return connect()


def require_backend() -> Backend:
    """The backend, or an on-screen explanation and a stop if the dashboard is not set up."""
    try:
        return get_backend()
    except ConfigError as exc:
        st.error(str(exc))
        st.stop()


@st.cache_data(ttl=CACHE_SECONDS, show_spinner="Loading your data from AWS...")
def load_tables() -> tuple[dict[str, pl.DataFrame], float]:
    """The prepared tables and how long loading them took (seconds)."""
    started = time.perf_counter()
    data = get_backend().data
    tables = data.load_all()
    tables["activities"] = tables["activities"].join(data.terrain_summary(), on="activity_id", how="left")
    return tables, time.perf_counter() - started


@st.cache_data(ttl=CACHE_SECONDS, show_spinner="Loading the activity's samples...")
def activity_stream(activity_id: int, start_date_local: date) -> pl.DataFrame | None:
    """The samples of one activity, or None if it has none."""
    return get_backend().data.activity_stream(activity_id, start_date_local)


@st.cache_data(ttl=CACHE_SECONDS, show_spinner=False)
def terrain_profile(activity_id: int, start_date_local: date) -> pl.DataFrame | None:
    """Terrain heights for the rows of one activity's stream, or None if not computed."""
    return get_backend().data.terrain_profile(activity_id, start_date_local)


@st.cache_data(ttl=CACHE_SECONDS, show_spinner=False)
def overrides() -> list[dict[str, Any]]:
    """The activity corrections (a few items). Cleared when one is saved."""
    return get_backend().state.overrides()


def _stored_sport(activity_id: int) -> str | None:
    found = [o for o in get_backend().state.overrides() if o["activity_id"] == activity_id]
    return found[0]["sport_group"] if found else None


def save_override(activity_id: int, exclude_from_records: bool, sport_group: str | None,
                  note: str = "") -> bool:
    """Store a correction. A changed sport also asks processing to re-process the activity.

    Returns True when processing was asked to run.
    """
    state = get_backend().state
    sport_changed = _stored_sport(activity_id) != (sport_group or None)
    state.save_override(activity_id, exclude_from_records, sport_group, note)
    overrides.clear()
    if sport_changed:
        state.request_recompute("changed")
    return sport_changed


def delete_override(activity_id: int) -> bool:
    state = get_backend().state
    had_sport = _stored_sport(activity_id) is not None
    state.delete_override(activity_id)
    overrides.clear()
    if had_sport:
        state.request_recompute("changed")
    return had_sport


def settings() -> dict[str, Any]:
    """Not cached: one small item, and the Settings page must show what is stored."""
    return get_backend().state.settings()


def save_settings(values: dict[str, Any]) -> None:
    """Store the settings and start a full recompute in AWS."""
    state = get_backend().state
    state.save_settings(values)
    state.request_recompute("all")


def corrected_activities() -> pl.DataFrame:
    """The activities with their corrections applied (sport, excluded from records)."""
    from .records_logic import apply_overrides

    tables, _ = load_tables()
    return apply_overrides(tables["activities"], overrides())


def sync_status() -> dict[str, Any]:
    """Not cached: it is a few small items and should always be current."""
    return get_backend().state.sync_status()


def request_sync() -> str:
    return get_backend().state.request_sync()


def identity() -> str:
    return get_backend().identity_arn()
