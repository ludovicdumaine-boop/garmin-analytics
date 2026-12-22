"""Settings page logic."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

from dashboard_core import settings_logic as logic

NOW = datetime(2026, 12, 21, 12, tzinfo=timezone.utc)


def test_defaults_fill_what_is_missing() -> None:
    values = logic.with_defaults({"zone_mode": "custom", "hr_max": 193.0})
    assert values["custom_floors"] == (100, 140, 147, 155, 164)
    assert values["hr_max"] == 193 and values["hr_rest"] is None


def test_zones_from_lactate_threshold() -> None:
    assert logic.floors_from_lthr(164) == (100, 139, 148, 156, 164)


def test_validation() -> None:
    values = logic.with_defaults({"zone_mode": "custom"})
    assert logic.validate(values) == []
    assert logic.validate({**values, "custom_floors": (100, 150, 147, 155, 164)})
    assert logic.validate({**values, "hr_max": 160})  # Below the start of zone 5.
    assert logic.validate({**values, "hr_max": 190, "hr_rest": 195})


def test_differs() -> None:
    current = logic.with_defaults({})
    assert not logic.differs(dict(current), current)
    assert logic.differs({**current, "zone_mode": "custom"}, current)
    assert logic.differs({**current, "custom_floors": [100, 140, 147, 155, 165]}, current)


def test_recompute_status() -> None:
    saved = (NOW - timedelta(minutes=5)).isoformat()
    assert "Default settings" in logic.recompute_status(None, None, NOW)
    assert "running" in logic.recompute_status(saved, {"recorded_at": (NOW - timedelta(hours=2)).isoformat()}, NOW)
    after = (NOW - timedelta(minutes=1)).isoformat()
    assert "300 activities" in logic.recompute_status(saved, {"recorded_at": after, "remaining": 300}, NOW)
    assert "finished" in logic.recompute_status(saved, {"recorded_at": after, "remaining": 0}, NOW)
