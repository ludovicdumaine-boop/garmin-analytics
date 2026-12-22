"""Smoke tests: every page renders with small fake data (needs streamlit, polars, plotly)."""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import pytest

pl = pytest.importorskip("polars")
pytest.importorskip("pyarrow")  # The data-access module imports it.
pytest.importorskip("plotly")
testing = pytest.importorskip("streamlit.testing.v1")

from dashboard_core import access  # noqa: E402

VIEWS = Path(__file__).parents[3] / "src" / "app" / "views"
TODAY = date.today()
THIS_MONDAY = TODAY - timedelta(days=TODAY.weekday())


def _tables(with_load: bool = True) -> dict[str, Any]:
    days = [TODAY - timedelta(days=d) for d in range(120)] if with_load else []
    # Explicit types, so an empty table still has typed columns.
    training_load = pl.DataFrame(
        {
            "date": days,
            "sport_group": ["all"] * len(days),
            "daily_trimp": [50.0] * len(days),
            "acute": [40.0] * len(days),
            "chronic": [35.0] * len(days),
            "acwr": [1.14] * len(days),
            "form": [-5.0] * len(days),
            "activities": [1] * len(days),
            "activities_with_trimp": [1] * len(days),
        },
        schema={
            "date": pl.Date,
            "sport_group": pl.String,
            "daily_trimp": pl.Float64,
            "acute": pl.Float64,
            "chronic": pl.Float64,
            "acwr": pl.Float64,
            "form": pl.Float64,
            "activities": pl.Int64,
            "activities_with_trimp": pl.Int64,
        },
    )
    volume = pl.DataFrame(
        {
            "week_start": [THIS_MONDAY, THIS_MONDAY - timedelta(days=7)],
            "sport_group": ["all", "all"],
            "count": [2, 3],
            "distance_m": [20000.0, 30000.0],
            "duration_s": [6000.0, 9000.0],
            "elevation_gain_m": [100.0, 200.0],
        },
        schema_overrides={"week_start": pl.Date},
    )
    activities = pl.DataFrame(
        {"activity_id": [1], "start_date_local": [TODAY]}, schema_overrides={"start_date_local": pl.Date}
    )
    return {
        "training_load": training_load,
        "volume": volume,
        "activities": activities,
        "daily_metrics": pl.DataFrame({"date": []}),
    }


def _status() -> dict[str, Any]:
    recent = (datetime.now(tz=timezone.utc) - timedelta(hours=3)).isoformat()
    return {
        "bookmark": None,
        "ingestion": {"recorded_at": recent, "mode": "incremental", "activities_fetched": 2,
                      "failed": 0, "success": True},
        "processing": {"recorded_at": recent, "mode": "sync", "processed": 2, "remaining": 0},
        "compaction": None,
        "failed_activities": [{"pk": "PROCESSING_FAILED", "sk": "42", "reason": "bad file"}],
    }


@pytest.fixture()
def fake_access(monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    calls: dict[str, Any] = {"sync_requests": 0}

    def request_sync() -> str:
        calls["sync_requests"] += 1
        return "abcdef12-0000"

    monkeypatch.setattr(access, "require_backend", lambda: None)
    monkeypatch.setattr(access, "load_tables", lambda: (_tables(), 0.5))
    monkeypatch.setattr(access, "sync_status", _status)
    monkeypatch.setattr(access, "request_sync", request_sync)
    return calls


def _run(view: str) -> Any:
    return testing.AppTest.from_file(str(VIEWS / view), default_timeout=30).run()


def test_overview_renders(fake_access: dict[str, Any]) -> None:
    app = _run("overview.py")
    assert not app.exception
    labels = {metric.label: metric.value for metric in app.metric}
    assert labels["Acute load (7 days)"] == "40"
    assert labels["ACWR"] == "1.14"
    assert labels["Activities"] == "2"
    assert labels["Distance"] == "20.0 km"
    assert not app.warning  # Full coverage and a recent sync: nothing to warn about.


def test_overview_shows_a_failed_sync(
    fake_access: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    status = _status()
    status["ingestion"]["error_message"] = "GarminAuthError: Token exchange failed with HTTP 500"
    monkeypatch.setattr(access, "sync_status", lambda: status)
    app = _run("overview.py")
    assert not app.exception
    assert any("The last sync failed" in error.value for error in app.error)
    assert {m.label: m.value for m in app.metric}["Last sync run"].startswith("Failed")


def test_overview_handles_an_empty_training_load(
    fake_access: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(access, "load_tables", lambda: (_tables(with_load=False), 0.5))
    app = _run("overview.py")
    assert not app.exception
    assert any("No training load yet" in info.value for info in app.info)


def test_overview_warns_about_low_heart_rate_coverage(
    fake_access: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    tables = _tables()
    tables["training_load"] = tables["training_load"].with_columns(
        pl.lit(0).alias("activities_with_trimp")
    )
    monkeypatch.setattr(access, "load_tables", lambda: (tables, 0.5))
    app = _run("overview.py")
    assert any("no heart-rate data" in warning.value for warning in app.warning)


def test_sync_page_renders_and_requests_a_sync(fake_access: dict[str, Any]) -> None:
    app = _run("sync.py")
    assert not app.exception
    button = next(b for b in app.button if b.label == "Sync now")
    button.click()
    app.run()
    assert fake_access["sync_requests"] == 1
    assert any("Sync requested" in success.value for success in app.success)
