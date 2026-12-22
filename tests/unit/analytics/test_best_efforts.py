"""Best efforts on synthetic streams (sampled every 5 s, like smart recording)."""
from __future__ import annotations

import pytest

from garmin_analytics_analytics.best_efforts import best_speeds, best_times


def _stream(segments: list[tuple[int, float]], step: int = 5) -> tuple[list[float], list[float]]:
    """segments: (seconds, speed m/s). Returns time and cumulative distance."""
    t, d = [0.0], [0.0]
    for seconds, speed in segments:
        for _ in range(seconds // step):
            t.append(t[-1] + step)
            d.append(d[-1] + speed * step)
    return t, d


def test_constant_speed() -> None:
    t, d = _stream([(1200, 3.0)])
    speeds = best_speeds(t, d, (60, 600))
    assert speeds[60] == pytest.approx(3.0)
    assert speeds[600] == pytest.approx(3.0)


def test_finds_the_fast_part() -> None:
    t, d = _stream([(600, 2.0), (600, 4.0)])
    assert best_speeds(t, d, (300,))[300] == pytest.approx(4.0)


def test_duration_longer_than_activity_is_none() -> None:
    t, d = _stream([(120, 3.0)])
    assert best_speeds(t, d, (600,))[600] is None


def test_best_time_uses_whole_samples() -> None:
    # 15 m per sample: 1000 m needs 67 samples = 335 s.
    t, d = _stream([(1200, 3.0)])
    assert best_times(t, d, (1000.0,))[1000.0] == pytest.approx(335.0)


def test_distance_longer_than_activity_is_none() -> None:
    t, d = _stream([(300, 3.0)])
    assert best_times(t, d, (5000.0,))[5000.0] is None


def test_a_stationary_pause_is_removed_not_a_break() -> None:
    # 600 s at 3 m/s (1800 m), a 10-minute stop at the same spot (auto-pause at a
    # traffic light), then 600 s at 3 m/s (1800 m).
    t1, d1 = _stream([(600, 3.0)])
    t2 = [t1[-1] + 600 + x for x in t1]
    d2 = [d1[-1] + x for x in d1]
    t, d = t1 + t2, d1 + d2
    # 3000 m is 1000 s of moving time; the 600 s stop does not count.
    assert best_times(t, d, (3000.0,))[3000.0] == pytest.approx(1000.0)
    assert best_times(t, d, (1000.0,))[1000.0] == pytest.approx(335.0)


def test_distance_jump_across_a_pause_is_not_credited() -> None:
    # Real-data bug: the watch paused for 5 minutes while distance jumped 2 km.
    # Each stretch is 600 s at 3 m/s = 1800 m, enough for a 1000 m effort.
    t1, d1 = _stream([(600, 3.0)])
    t2 = [t1[-1] + 300 + x for x in t1]
    d2 = [d1[-1] + 2000.0 + x for x in d1]
    t, d = t1 + t2, d1 + d2
    best = best_times(t, d, (1000.0,))[1000.0]
    assert best == pytest.approx(335.0)  # Not about 1 second.
    speed = best_speeds(t, d, (60,))[60]
    assert speed == pytest.approx(3.0)


def test_gps_jump_inside_continuous_recording_is_a_break() -> None:
    # Distance leaps 1500 m between two samples 5 s apart (300 m/s).
    t, d = _stream([(600, 3.0)])  # 1800 m per stretch.
    t = t + [t[-1] + 5 + x for x in t]
    d = d + [d[-1] + 1500.0 + x for x in d]
    assert best_times(t, d, (1000.0,))[1000.0] == pytest.approx(335.0)
