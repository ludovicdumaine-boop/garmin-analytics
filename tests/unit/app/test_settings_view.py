"""Smoke test of the Settings page."""
from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

pytest.importorskip("polars")
pytest.importorskip("pyarrow")
testing = pytest.importorskip("streamlit.testing.v1")

from dashboard_core import access  # noqa: E402

VIEW = Path(__file__).parents[3] / "src" / "app" / "views" / "settings.py"


@pytest.fixture()
def saved(monkeypatch: pytest.MonkeyPatch) -> list[dict[str, Any]]:
    calls: list[dict[str, Any]] = []
    monkeypatch.setattr(access, "require_backend", lambda: None)
    monkeypatch.setattr(access, "settings", lambda: {})
    monkeypatch.setattr(access, "save_settings", lambda values: calls.append(values))
    monkeypatch.setattr(access, "sync_status", lambda: {
        "processing": None, "failed_activities": [{"sk": "42", "reason": "bad file"}]})
    return calls


def _run() -> Any:
    return testing.AppTest.from_file(str(VIEW), default_timeout=60).run()


def test_renders_with_defaults(saved: list[Any]) -> None:
    app = _run()
    assert not app.exception
    save = next(b for b in app.button if b.label == "Save and recompute")
    assert save.disabled  # Nothing changed yet.


def test_switch_to_my_zones_and_save(saved: list[Any]) -> None:
    app = _run()
    app.radio[0].set_value("custom").run()
    assert not app.exception
    assert any("zone 2: 140–146" in c.value for c in app.caption)
    next(b for b in app.button if b.label == "Save and recompute").click().run()
    assert saved and saved[0]["zone_mode"] == "custom"
    assert saved[0]["custom_floors"] == [100, 140, 147, 155, 164]
    assert saved[0]["custom_sports"] == "foot"
