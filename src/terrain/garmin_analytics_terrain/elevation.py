"""Elevation gain and loss from an altitude series. Pure functions, no AWS."""

from __future__ import annotations

from collections.abc import Sequence


def smooth(values: Sequence[float], window: int) -> list[float]:
    """Trailing moving average over `window` samples (1 means no smoothing)."""
    if window <= 1:
        return list(values)
    out: list[float] = []
    total = 0.0
    for i, value in enumerate(values):
        total += value
        if i >= window:
            total -= values[i - window]
        out.append(total / min(i + 1, window))
    return out


def gain_loss(values: Sequence[float], min_climb_m: float) -> tuple[float, float]:
    """Total climb and descent, counting a move only once it exceeds `min_climb_m`.

    The altitude series is followed from turning point to turning point. A
    reversal smaller than `min_climb_m` is treated as noise and ignored, so
    small wiggles do not add up to a large total.
    """
    if len(values) < 2:
        return 0.0, 0.0
    gain = loss = 0.0
    anchor = values[0]  # Last confirmed turning point.
    candidate = values[0]  # Highest (rising) or lowest (falling) value since the anchor.
    direction = 0  # 1 rising, -1 falling, 0 not yet decided.
    for value in values[1:]:
        if direction == 0:
            if value - anchor >= min_climb_m:
                direction, candidate = 1, value
            elif anchor - value >= min_climb_m:
                direction, candidate = -1, value
        elif direction == 1:
            if value > candidate:
                candidate = value
            elif candidate - value >= min_climb_m:
                gain += candidate - anchor
                anchor, direction, candidate = candidate, -1, value
        else:
            if value < candidate:
                candidate = value
            elif value - candidate >= min_climb_m:
                loss += anchor - candidate
                anchor, direction, candidate = candidate, 1, value
    if direction == 1:
        gain += candidate - anchor
    elif direction == -1:
        loss += anchor - candidate
    return gain, loss
