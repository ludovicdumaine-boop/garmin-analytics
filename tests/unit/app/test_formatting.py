"""Display formatting (metric units, English)."""
from __future__ import annotations

import pytest

from dashboard_core import formatting as fmt


@pytest.mark.parametrize(
    ("seconds", "expected"),
    [(3172, "52m 52s"), (5400, "1h 30m"), (59, "0m 59s"), (3600, "1h 00m"), (None, "–")],
)
def test_format_duration(seconds: float | None, expected: str) -> None:
    assert fmt.format_duration(seconds) == expected


@pytest.mark.parametrize(
    ("speed", "expected"),
    [(2.955, "5:38 /km"), (3.3333, "5:00 /km"), (0, "–"), (None, "–")],
)
def test_format_pace(speed: float | None, expected: str) -> None:
    assert fmt.format_pace(speed) == expected


def test_format_km_and_speed() -> None:
    assert fmt.format_km(9373.7) == "9.4 km"
    assert fmt.format_km(None) == "–"
    assert fmt.format_speed(10.0) == "36.0 km/h"


def test_pct_change_and_delta() -> None:
    assert fmt.pct_change(110.0, 100.0) == pytest.approx(10.0)
    assert fmt.pct_change(50.0, 100.0) == pytest.approx(-50.0)
    assert fmt.pct_change(5.0, 0.0) is None
    assert fmt.pct_change(None, 3.0) is None
    assert fmt.format_delta(12.4) == "+12%"
    assert fmt.format_delta(-3.6) == "-4%"
    assert fmt.format_delta(None) is None


@pytest.mark.parametrize(
    ("hours", "expected"),
    [(None, "not recorded yet"), (0.2, "12 min ago"), (5.0, "5 h ago"), (72.0, "3 days ago")],
)
def test_format_age(hours: float | None, expected: str) -> None:
    assert fmt.format_age(hours) == expected
