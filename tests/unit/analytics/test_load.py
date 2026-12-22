"""EWMA acute/chronic load and ACWR (Williams et al. 2017)."""
from __future__ import annotations

from datetime import date, timedelta

import pytest

from garmin_analytics_analytics.load import ewma, training_load


def test_ewma_worked_example() -> None:
    # N = 7 gives lambda = 2 / 8 = 0.25.
    assert ewma([10.0, 0.0], 7) == pytest.approx([2.5, 1.875])


def test_first_day_values() -> None:
    start = date(2024, 1, 1)
    rows = training_load({start: 10.0}, start, start)
    assert rows[0]["acute"] == pytest.approx(10 * 2 / 8)
    assert rows[0]["chronic"] == pytest.approx(10 * 2 / 29)
    assert rows[0]["form"] == pytest.approx(rows[0]["chronic"] - rows[0]["acute"])


def test_acwr_needs_28_days_of_history() -> None:
    start = date(2024, 1, 1)
    loads = {start + timedelta(days=k): 10.0 for k in range(60)}
    rows = training_load(loads, start, start + timedelta(days=59))
    assert all(r["acwr"] is None for r in rows[:27])
    assert rows[27]["acwr"] is not None


def test_constant_load_converges_to_acwr_one() -> None:
    start = date(2024, 1, 1)
    loads = {start + timedelta(days=k): 10.0 for k in range(365)}
    rows = training_load(loads, start, start + timedelta(days=364))
    assert rows[-1]["acwr"] == pytest.approx(1.0, abs=0.01)


def test_days_without_activity_count_as_zero() -> None:
    start = date(2024, 1, 1)
    rows = training_load({start: 10.0}, start, start + timedelta(days=2))
    assert [r["daily_trimp"] for r in rows] == [10.0, 0.0, 0.0]
    assert rows[1]["acute"] < rows[0]["acute"]


def test_empty_range() -> None:
    assert training_load({}, date(2024, 1, 2), date(2024, 1, 1)) == []
