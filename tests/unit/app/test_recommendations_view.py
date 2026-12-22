"""Smoke test of the Recommendations page with small fake data."""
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

VIEW = Path(__file__).parents[3] / "src" / "app" / "views" / "recommendations.py"
TODAY = date.today()


def _tables(acwr: float = 1.0, with_activities: bool = True) -> dict[str, Any]:
    days = [TODAY - timedelta(days=d) for d in range(0, 120, 3)] if with_activities else []
    activities = pl.DataFrame(
        {
            "activity_id": list(range(len(days))),
            "start_date_local": days,
            "start_time": [datetime(d.year, d.month, d.day, 8) for d in days],
            "sport_group": ["running"] * len(days),
            "intensity_class": [("easy", "easy", "easy", "hard")[i % 4] for i in range(len(days))],
        },
        schema_overrides={"activity_id": pl.Int64, "start_date_local": pl.Date,
                          "start_time": pl.Datetime, "sport_group": pl.String,
                          "intensity_class": pl.String},
    )
    load_days = [TODAY - timedelta(days=d) for d in range(60)]
    training_load = pl.DataFrame(
        {"date": load_days, "sport_group": ["all"] * 60, "acwr": [acwr] * 60,
         "acute": [50.0] * 60, "chronic": [50.0] * 60, "form": [0.0] * 60},
        schema_overrides={"date": pl.Date},
    )
    rhr_days = [TODAY - timedelta(days=d) for d in range(150)]
    daily = pl.DataFrame({"date": rhr_days, "resting_hr": [50.0 + (d % 3) for d in range(150)]},
                         schema_overrides={"date": pl.Date})
    return {"activities": activities, "training_load": training_load, "daily_metrics": daily}


@pytest.fixture()
def fake_access(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(access, "require_backend", lambda: None)
    monkeypatch.setattr(access, "load_tables", lambda: (_tables(), 0.1))
    monkeypatch.setattr(access, "overrides", lambda: [])


def _run() -> Any:
    return testing.AppTest.from_file(str(VIEW), default_timeout=60).run()


def test_page_renders(fake_access: None) -> None:
    app = _run()
    assert not app.exception
    labels = {m.label: m.value for m in app.metric}
    assert labels["Recovery status"] == "Normal"
    assert labels["ACWR"] == "1.00"


def test_high_load_warns(fake_access: None, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(access, "load_tables", lambda: (_tables(acwr=1.6), 0.1))
    app = _run()
    assert not app.exception
    assert {m.label: m.value for m in app.metric}["Recovery status"] == "High risk"
    assert any("ramping up fast" in w.value for w in app.warning)
    assert app.error  # The rest recommendation.


def test_no_recent_activities(fake_access: None, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(access, "load_tables", lambda: (_tables(with_activities=False), 0.1))
    app = _run()
    assert not app.exception
    assert any("No activity in the last 28 days" in i.value for i in app.info)
