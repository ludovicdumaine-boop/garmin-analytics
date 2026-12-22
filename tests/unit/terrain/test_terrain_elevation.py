"""Elevation gain and loss from an altitude series."""
from __future__ import annotations

import pytest

from garmin_analytics_terrain.elevation import gain_loss, smooth


class TestSmooth:
    def test_window_of_one_changes_nothing(self) -> None:
        assert smooth([1.0, 5.0, 2.0], 1) == [1.0, 5.0, 2.0]

    def test_trailing_average(self) -> None:
        assert smooth([2.0, 4.0, 6.0, 8.0], 2) == [2.0, 3.0, 5.0, 7.0]


class TestGainLoss:
    def test_steady_climb(self) -> None:
        assert gain_loss([0.0, 5.0, 10.0, 20.0], 3.0) == (20.0, 0.0)

    def test_climb_then_descent(self) -> None:
        gain, loss = gain_loss([0.0, 10.0, 20.0, 5.0], 3.0)
        assert (gain, loss) == (20.0, 15.0)

    def test_small_wiggles_are_ignored(self) -> None:
        wiggles = [100.0, 101.0, 100.0, 101.5, 100.5, 101.0] * 20
        assert gain_loss(wiggles, 3.0) == (0.0, 0.0)

    def test_reversals_above_the_threshold_count(self) -> None:
        gain, loss = gain_loss([0.0, 10.0, 0.0, 10.0], 3.0)
        assert gain == pytest.approx(20.0)
        assert loss == pytest.approx(10.0)

    def test_a_dip_smaller_than_the_threshold_does_not_split_a_climb(self) -> None:
        assert gain_loss([0.0, 10.0, 8.0, 20.0], 3.0)[0] == pytest.approx(20.0)

    def test_gain_minus_loss_equals_net_change(self) -> None:
        values = [0.0, 12.0, 4.0, 30.0, 18.0, 25.0]
        gain, loss = gain_loss(values, 3.0)
        assert gain - loss == pytest.approx(values[-1] - values[0])

    def test_too_short(self) -> None:
        assert gain_loss([5.0], 3.0) == (0.0, 0.0)
        assert gain_loss([], 3.0) == (0.0, 0.0)
