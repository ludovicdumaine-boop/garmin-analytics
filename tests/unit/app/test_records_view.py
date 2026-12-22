"""Smoke test of the Records page with small fake data."""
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

VIEW = Path(__file__).parents[3] / "src" / "app" / "views" / "records.py"


def _activities(empty: bool = False) -> Any:
    days = [] if empty else [date(2025, 1, 1) + timedelta(days=30 * i) for i in range(6)]
    n = len(days)
    return pl.DataFrame(
        {
            "activity_id": list(range(1, n + 1)),
            "name": [f"Run {i}" for i in range(n)],
            "start_date_local": days,
            "sport_group": ["running"] * (n - 1) + ["cycling"] * min(n, 1),
            "distance_m": [10000.0 + 1000 * i for i in range(n)],
            "elevation_gain_m": [100.0] * n,
            "terrain_gain_m": [80.0] * n,
            "best_time_1000m": [300.0 - 5 * i for i in range(n)],
            "best_speed_60s": [3.5 + 0.1 * i for i in range(n)],
        },
        schema_overrides={"activity_id": pl.Int64, "name": pl.String, "sport_group": pl.String,
                          "start_date_local": pl.Date, "distance_m": pl.Float64,
                          "elevation_gain_m": pl.Float64, "terrain_gain_m": pl.Float64,
                          "best_time_1000m": pl.Float64, "best_speed_60s": pl.Float64},
    )


@pytest.fixture()
def saved(monkeypatch: pytest.MonkeyPatch) -> list[tuple[Any, ...]]:
    calls: list[tuple[Any, ...]] = []
    overrides = [{"activity_id": 2, "exclude_from_records": True, "sport_group": None,
                  "note": "GPS glitch"}]
    monkeypatch.setattr(access, "require_backend", lambda: None)
    monkeypatch.setattr(access, "load_tables", lambda: ({"activities": _activities()}, 0.1))
    monkeypatch.setattr(access, "overrides", lambda: overrides)
    monkeypatch.setattr(access, "save_override", lambda *args: calls.append(("save", *args)))
    monkeypatch.setattr(access, "delete_override", lambda *args: calls.append(("delete", *args)))
    return calls


def _run() -> Any:
    return testing.AppTest.from_file(str(VIEW), default_timeout=60).run()


def test_records_render(saved: list[Any]) -> None:
    app = _run()
    assert not app.exception
    assert any("left out of the records" in m.value for m in app.markdown)


def test_record_history_and_exclusion(saved: list[Any]) -> None:
    app = _run()
    app.selectbox[0].set_value(0).run()  # Fastest 1 km.
    assert not app.exception
    assert any("history" in h.value for h in app.subheader)
    next(b for b in app.button if b.label.startswith("Leave this activity")).click().run()
    assert saved and saved[0][0] == "save" and saved[0][2] is True


def test_removing_a_correction(saved: list[Any]) -> None:
    app = _run()
    next(b for b in app.button if b.label == "Remove").click().run()
    assert ("delete", 2) in saved


def test_cycling_records(saved: list[Any]) -> None:
    app = _run()
    app.radio[0].set_value("cycling").run()
    assert not app.exception


def test_no_activities(saved: list[Any], monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(access, "load_tables", lambda: ({"activities": _activities(empty=True)}, 0.1))
    app = _run()
    assert not app.exception
    assert any("No records yet" in i.value for i in app.info)
