"""Training load: acute and chronic load, ACWR and form.

Acute and chronic load are exponentially weighted moving averages (EWMA) of
daily TRIMP, as proposed in:
Williams, S., West, S., Cross, M.J., Stokes, K.A. (2017). Better way to
determine the acute:chronic workload ratio? British Journal of Sports
Medicine, 51(3), 209-210.

    EWMA_today = load_today x lambda + (1 - lambda) x EWMA_yesterday
    lambda     = 2 / (N + 1),  N = 7 (acute) or 28 (chronic)

ACWR = acute / chronic, reported only once 28 days of history exist.
Form = chronic - acute.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import date, timedelta
from typing import Any

ACUTE_DAYS = 7
CHRONIC_DAYS = 28


def ewma(values: Sequence[float], n: int) -> list[float]:
    """EWMA with lambda = 2 / (n + 1), starting from 0."""
    lam = 2.0 / (n + 1)
    out: list[float] = []
    current = 0.0
    for value in values:
        current = value * lam + (1.0 - lam) * current
        out.append(current)
    return out


def training_load(daily_load: Mapping[date, float], start: date, end: date) -> list[dict[str, Any]]:
    """One row per day from start to end (days without activity have load 0)."""
    if end < start:
        return []
    days = [start + timedelta(days=k) for k in range((end - start).days + 1)]
    loads = [daily_load.get(d, 0.0) for d in days]
    acute = ewma(loads, ACUTE_DAYS)
    chronic = ewma(loads, CHRONIC_DAYS)
    rows = []
    for k, d in enumerate(days):
        has_history = k >= CHRONIC_DAYS - 1
        acwr = acute[k] / chronic[k] if has_history and chronic[k] > 0 else None
        rows.append(
            {
                "date": d,
                "daily_trimp": loads[k],
                "acute": acute[k],
                "chronic": chronic[k],
                "acwr": acwr,
                "form": chronic[k] - acute[k],
            }
        )
    return rows
