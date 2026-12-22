"""Best efforts within one activity.

A best effort must be built from trustworthy, continuous movement. The stream is
walked sample by sample and each step is classified:

- Normal step: time advances by the real time between the samples.
- Pause (more than MAX_GAP_S between samples, and the distance barely changed,
  at most PAUSE_SPEED_MPS on average): the watch was paused while the athlete
  stood still, for example at a traffic light with auto-pause. The pause is
  removed from the time axis and the effort carries on across it.
- Break (the stream is cut here and no effort may span it): time does not move
  forwards, the distance goes backwards, the distance implies more than
  MAX_SPEED_MPS (a GPS jump), or the athlete moved during a long gap. In that
  last case the watch lost the track, so the distance covered is not reliable.

Each scan uses a two-pointer window, so it is O(n). Windows are made of whole
samples, without interpolation, so with smart recording a window can be a few
seconds or metres longer than its target.
"""

from __future__ import annotations

from collections.abc import Iterator, Sequence

MAX_GAP_S = 30.0
MAX_SPEED_MPS = 30.0  # 108 km/h: faster than any sport here, so a jump is a glitch.
PAUSE_SPEED_MPS = 0.5  # At most this on average across a gap: the athlete was standing still.

DURATIONS_S: tuple[int, ...] = (60, 180, 300, 600, 1200, 3600)
RUN_DISTANCES_M: tuple[float, ...] = (1000.0, 1609.344, 5000.0, 10000.0, 15000.0, 21097.5, 42195.0)
RIDE_DISTANCES_M: tuple[float, ...] = (20000.0, 40000.0)


def continuous_segments(
    t: Sequence[float], distance: Sequence[float]
) -> Iterator[tuple[list[float], list[float]]]:
    """Yield (time, distance) for each continuous stretch, with pauses removed.

    The yielded time starts at 0 in each stretch and only counts moving time.
    """
    if len(t) < 2:
        return
    times, dists = [0.0], [distance[0]]
    for k in range(1, len(t)):
        dt = t[k] - t[k - 1]
        dd = distance[k] - distance[k - 1]
        broken = (
            dt <= 0
            or dd < 0
            or dd / dt > MAX_SPEED_MPS
            or (dt > MAX_GAP_S and dd / dt > PAUSE_SPEED_MPS)
        )
        if broken:
            if len(times) >= 2:
                yield times, dists
            times, dists = [0.0], [distance[k]]
            continue
        times.append(times[-1] + (0.0 if dt > MAX_GAP_S else dt))
        dists.append(distance[k])
    if len(times) >= 2:
        yield times, dists


def best_speeds(
    t: Sequence[float], distance: Sequence[float], durations: Sequence[int] = DURATIONS_S
) -> dict[int, float | None]:
    """Highest average speed (m/s) over at least each duration (s).

    t is the real time in seconds since the start (pauses are not removed).
    """
    result: dict[int, float | None] = {target: None for target in durations}
    for seg_t, seg_d in continuous_segments(t, distance):
        for target in durations:
            best = _best_speed(seg_t, seg_d, target)
            current = result[target]
            if best is not None and (current is None or best > current):
                result[target] = best
    return result


def _best_speed(t: Sequence[float], distance: Sequence[float], target: int) -> float | None:
    best: float | None = None
    i = 0
    for j in range(len(t)):
        # Keep the shortest window ending at j that still covers the target.
        while i + 1 <= j and t[j] - t[i + 1] >= target:
            i += 1
        span = t[j] - t[i]
        if span >= target and span > 0:
            speed = (distance[j] - distance[i]) / span
            if best is None or speed > best:
                best = speed
    return best


def best_times(
    t: Sequence[float], distance: Sequence[float], distances: Sequence[float]
) -> dict[float, float | None]:
    """Shortest time (s) to cover each distance (m).

    t is the real time in seconds since the start (pauses are not removed).
    """
    result: dict[float, float | None] = {target: None for target in distances}
    for seg_t, seg_d in continuous_segments(t, distance):
        for target in distances:
            best = _best_time(seg_t, seg_d, target)
            current = result[target]
            if best is not None and (current is None or best < current):
                result[target] = best
    return result


def _best_time(t: Sequence[float], distance: Sequence[float], target: float) -> float | None:
    best: float | None = None
    i = 0
    for j in range(len(t)):
        while i + 1 <= j and distance[j] - distance[i + 1] >= target:
            i += 1
        if distance[j] - distance[i] >= target:
            elapsed = t[j] - t[i]
            if elapsed > 0 and (best is None or elapsed < best):
                best = elapsed
    return best
