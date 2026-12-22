"""Smoke test of the Activities page with small fake data."""
from __future__ import annotations

from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

pl = pytest.importorskip("polars")
pytest.importorskip("pyarrow")
pytest.importorskip("plotly")
testing = pytest.importorskip("streamlit.testing.v1")

from dashboard_core import access  # noqa: E402

VIEW = Path(__file__).parents[3] / "src" / "app" / "views" / "activities.py"
DAY = date(2026, 3, 1)


def _activities(status: str = "ok") -> Any:
    zones = {f"hr_zone_s_{i}": float(100 * i) for i in range(6)}
    return pl.DataFrame(
        {
            "activity_id": [10, 11],
            "name": ["Easy run", "Long ride"],
            "sport_group": ["running", "cycling"],
            "start_time": [datetime(2026, 3, 1, 8), datetime(2026, 2, 28, 8)],
            "start_date_local": [DAY, DAY - timedelta(days=1)],
            "distance_m": [5000.0, 30000.0],
            "duration_s": [1500.0, 3600.0],
            "elevation_gain_m": [20.0, 300.0],
            "avg_hr": [150.0, 130.0],
            "max_hr": [170.0, 160.0],
            "avg_speed_mps": [3.3, 8.3],
            "trimp": [60.0, None],
            "intensity_class": ["easy", "unknown"],
            "stream_status": [status, "no_file"],
            "zone_source": ["garmin_activity", None],
            "best_time_1000m": [270.0, None],
            "terrain_status": ["ok", None],
            "terrain_gain_m": [80.0, None],
            "terrain_loss_m": [75.0, None],
            "garmin_stream_gain_m": [900.0, None],
            "terrain_offset_m": [-120.0, None],
            **{k: [v, None] for k, v in zones.items()},
        },
    )


def _stream() -> Any:
    seconds = list(range(0, 1500))
    return pl.DataFrame(
        {
            "t_offset_s": [float(t) for t in seconds],
            "distance_m": [t * 3.3 for t in seconds],
            "hr": [150.0] * len(seconds),
            "speed_mps": [3.3] * len(seconds),
            "altitude_m": [100.0 + t / 100 for t in seconds],
            "lat": [48.0 + t / 100000 for t in seconds],
            "lon": [2.0 + t / 100000 for t in seconds],
        }
    )


@pytest.fixture()
def fake_access(monkeypatch: pytest.MonkeyPatch) -> None:
    tables = {"activities": _activities()}
    monkeypatch.setattr(access, "require_backend", lambda: None)
    monkeypatch.setattr(access, "load_tables", lambda: (tables, 0.1))
    monkeypatch.setattr(access, "overrides", lambda: [])
    monkeypatch.setattr(access, "activity_stream", lambda activity_id, day: _stream())
    monkeypatch.setattr(
        access, "terrain_profile",
        lambda activity_id, day: pl.DataFrame({"terrain_altitude_m": [100.0 + t / 50 for t in range(1500)]}),
    )


def _run() -> Any:
    return testing.AppTest.from_file(str(VIEW), default_timeout=60).run()


def test_list_renders_without_a_selection(fake_access: None) -> None:
    app = _run()
    assert not app.exception
    assert any("2 of 2 activities" in c.value for c in app.caption)
    assert not app.metric  # No detail until an activity is chosen.


def test_picking_an_activity_shows_its_detail(fake_access: None) -> None:
    app = _run()
    app.selectbox[0].set_value(0).run()  # Newest first: the easy run.
    assert not app.exception
    labels = {m.label: m.value for m in app.metric}
    assert labels["Distance"] == "5.0 km"
    assert labels["Average speed"] == "5:03 /km"
    assert labels["TRIMP"] == "60"


def test_terrain_figures_are_shown_next_to_garmin(fake_access: None) -> None:
    app = _run()
    app.selectbox[0].set_value(0).run()
    assert not app.exception
    labels = {m.label: m.value for m in app.metric}
    assert labels["Gain, Garmin (reported)"] == "20 m"
    assert labels["Gain, terrain model"] == "80 m"
    assert labels["Gain, Garmin samples"] == "900 m"
    assert any("Average offset to Garmin: -120 m" in c.value for c in app.caption)


def test_an_activity_without_a_file_shows_a_message(fake_access: None) -> None:
    app = _run()
    app.selectbox[0].set_value(1).run()
    assert not app.exception
    assert any("no original file" in info.value for info in app.info)


def test_an_empty_table_is_handled(fake_access: None, monkeypatch: pytest.MonkeyPatch) -> None:
    empty = {"activities": _activities().head(0)}
    monkeypatch.setattr(access, "load_tables", lambda: (empty, 0.1))
    app = _run()
    assert not app.exception
    assert any("No activities yet" in info.value for info in app.info)
