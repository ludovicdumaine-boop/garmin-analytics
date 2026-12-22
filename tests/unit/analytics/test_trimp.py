"""TRIMP (Banister 1991) with a worked example."""
from __future__ import annotations

import math

import pytest

from garmin_analytics_analytics.trimp import FEMALE, MALE, trimp_from_average, trimp_from_stream


def _constant_stream(hr: float, seconds: int) -> tuple[list[float | None], list[float]]:
    """One sample per second; the last sample represents no time."""
    return [hr] * (seconds + 1), [1.0] * seconds + [0.0]


def test_worked_example_male() -> None:
    # 30 min at HRr = 0.5 (HR 120, rest 60, max 180):
    # TRIMP = 30 x 0.5 x 0.64 x e^(1.92 x 0.5) = 25.07
    hr, durations = _constant_stream(120.0, 1800)
    expected = 30 * 0.5 * 0.64 * math.exp(1.92 * 0.5)
    assert trimp_from_stream(hr, durations, 60.0, 180.0, MALE) == pytest.approx(expected)
    assert expected == pytest.approx(25.07, abs=0.01)


def test_average_form_matches_constant_stream() -> None:
    hr, durations = _constant_stream(120.0, 1800)
    assert trimp_from_average(120.0, 1800.0, 60.0, 180.0) == pytest.approx(
        trimp_from_stream(hr, durations, 60.0, 180.0)
    )


def test_female_coefficients_give_a_different_value() -> None:
    hr, durations = _constant_stream(120.0, 1800)
    expected = 30 * 0.5 * 0.86 * math.exp(1.67 * 0.5)
    assert trimp_from_stream(hr, durations, 60.0, 180.0, FEMALE) == pytest.approx(expected)


def test_hr_below_rest_adds_nothing_and_above_max_is_capped() -> None:
    assert trimp_from_stream([50.0, 50.0], [60.0, 0.0], 60.0, 180.0) == 0.0
    capped = trimp_from_stream([200.0, 200.0], [60.0, 0.0], 60.0, 180.0)
    at_max = trimp_from_stream([180.0, 180.0], [60.0, 0.0], 60.0, 180.0)
    assert capped == pytest.approx(at_max)


@pytest.mark.parametrize(
    ("hr", "rest", "maximum"),
    [([None, None], 60.0, 180.0), ([120.0, 120.0], 180.0, 180.0)],
)
def test_returns_none_without_hr_or_with_invalid_range(
    hr: list[float | None], rest: float, maximum: float
) -> None:
    assert trimp_from_stream(hr, [60.0, 0.0], rest, maximum) is None


def test_average_form_needs_hr_and_duration() -> None:
    assert trimp_from_average(None, 1800.0, 60.0, 180.0) is None
    assert trimp_from_average(120.0, None, 60.0, 180.0) is None
