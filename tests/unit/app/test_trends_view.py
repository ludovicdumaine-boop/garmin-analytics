"""Smoke test of the Trends page with small fake data."""
from __future__ import annotations

from datetime import date, timedelta
from pathlib import Path
from typing import Any

import pytest

pl = pytest.importorskip("polars")
pytest.importorskip("pyarrow")
pytest.importorskip("plotly")
testing = pytest.importorskip("streamlit.testing.v1")

from dashboard_core import access  # noqa: E402

VIEW = Path(__file__).parents[3] / "src" / "app" / "views" / "trends.py"
TODAY = date.today()


def _tables(empty: bool = False) -> dict[str, Any]:
    days = [] if empty else [TODAY - timedelta(days=d) for d in range(0, 300, 5)]
    n = len(days)
    sports = ["running", "cycling", "hiking"]
    activities = pl.DataFrame(
        {
            "activity_id": list(range(n)),
            "start_date_local": days,
            "sport_group": [sports[i % 3] for i in range(n)],
            "distance_m": [10000.0] * n,
            "duration_s": [3600.0] * n,
            "moving_s": [3300.0] * n,
            "elevation_gain_m": [200.0] * n,
            "terrain_gain_m": [150.0 if i % 2 else None for i in range(n)],
            "terrain_status": ["ok" if i % 2 else "no_gps" for i in range(n)],
            "intensity_class": [("easy", "moderate", "hard", "unknown")[i % 4] for i in range(n)],
            "trimp": [None if i % 4 == 3 else 60.0 for i in range(n)],
            "avg_hr": [None if i % 4 == 3 else 145.0 for i in range(n)],
            "avg_speed_mps": [3.0 if i % 3 == 0 else 7.0 for i in range(n)],
            "best_time_1000m": [270.0 if i % 3 == 0 else None for i in range(n)],
            "best_time_5000m": [1500.0 if i % 3 == 0 else None for i in range(n)],
            "best_speed_60s": [4.0] * n,
            "best_speed_300s": [3.6] * n,
            **{f"hr_zone_s_{z}": [300.0] * n for z in range(6)},
        },
        schema_overrides={"activity_id": pl.Int64, "sport_group": pl.String,
                          "start_date_local": pl.Date, "terrain_gain_m": pl.Float64,
                          "trimp": pl.Float64, "avg_hr": pl.Float64,
                          "best_time_1000m": pl.Float64, "best_time_5000m": pl.Float64},
    )
    load_days = [TODAY - timedelta(days=d) for d in range(400)]
    training_load = pl.DataFrame(
        {"date": load_days, "sport_group": ["all"] * len(load_days),
         "daily_trimp": [30.0] * len(load_days), "acute": [40.0] * len(load_days),
         "chronic": [35.0] * len(load_days), "acwr": [1.1] * len(load_days),
         "form": [-5.0] * len(load_days), "activities": [1] * len(load_days),
         "activities_with_trimp": [1] * len(load_days)},
        schema_overrides={"date": pl.Date},
    )
    daily = pl.DataFrame(
        {"date": load_days, "resting_hr": [52.0 if i % 3 else None for i in range(len(load_days))],
         "vo2max_running": [50.0 if i % 30 == 0 else None for i in range(len(load_days))],
         "vo2max_cycling": [None] * len(load_days)},
        schema_overrides={"date": pl.Date, "resting_hr": pl.Float64,
                          "vo2max_running": pl.Float64, "vo2max_cycling": pl.Float64},
    )
    return {"activities": activities, "training_load": training_load,
            "daily_metrics": daily, "volume": pl.DataFrame()}


@pytest.fixture()
def fake_access(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(access, "require_backend", lambda: None)
    monkeypatch.setattr(access, "load_tables", lambda: (_tables(), 0.1))
    monkeypatch.setattr(access, "overrides", lambda: [])


def _run() -> Any:
    return testing.AppTest.from_file(str(VIEW), default_timeout=60).run()


def test_trends_render_for_all_sports(fake_access: None) -> None:
    app = _run()
    assert not app.exception
    assert any("activities from" in c.value for c in app.caption)
    assert any("heart-rate data" in c.value for c in app.caption)


@pytest.mark.parametrize("sport", ["running", "cycling", "hiking"])
def test_trends_render_for_one_sport(fake_access: None, sport: str) -> None:
    app = _run()
    app.selectbox[0].set_value(sport).run()
    assert not app.exception


def test_all_time_and_weekly(fake_access: None) -> None:
    app = _run()
    app.selectbox[1].set_value("All time").run()
    app.radio[0].set_value("Week").run()
    assert not app.exception


def test_garmin_elevation_source(fake_access: None) -> None:
    app = _run()
    app.radio[1].set_value("Garmin").run()
    assert not app.exception


def test_an_empty_table_is_handled(fake_access: None, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(access, "load_tables", lambda: (_tables(empty=True), 0.1))
    app = _run()
    assert not app.exception
    assert any("No activities yet" in info.value for info in app.info)
