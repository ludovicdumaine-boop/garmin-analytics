"""Time handling for activity streams.

Garmin watches using "smart recording" store a sample every few seconds, not
every second, so every per-sample calculation uses the real time between
samples. A gap longer than MAX_GAP_S is treated as a pause and counts as zero.
"""

from __future__ import annotations

from collections.abc import Sequence

MAX_GAP_S = 30.0


def sample_durations(t: Sequence[float], max_gap: float = MAX_GAP_S) -> list[float]:
    """Seconds each sample represents: the time until the next sample.

    0 across pauses longer than max_gap, and for the last sample.
    """
    durations = [0.0] * len(t)
    for i in range(len(t) - 1):
        gap = t[i + 1] - t[i]
        if 0 < gap <= max_gap:
            durations[i] = gap
    return durations


def active_time(t: Sequence[float], max_gap: float = MAX_GAP_S) -> list[float]:
    """Cumulative time with pauses (gaps over max_gap) removed, starting at 0."""
    if not t:
        return []
    out = [0.0]
    for i in range(1, len(t)):
        gap = t[i] - t[i - 1]
        out.append(out[-1] + (gap if 0 < gap <= max_gap else 0.0))
    return out
