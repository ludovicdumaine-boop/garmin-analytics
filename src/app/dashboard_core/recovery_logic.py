"""Recovery status and training recommendations (FR-11, FR-14). Heuristic and advisory.

Rules are those of docs/06-p4-design.md §3 and §4 (accepted as a starting
point; the thresholds become settings later). Plain values in, plain values
out: testable without Streamlit or AWS.

Sources: ACWR band 0.8–1.3 (Gabbett 2016, Br J Sports Med 50:273); the 80/20
intensity distribution (Seiler 2010, Int J Sports Physiol Perform 5:276).
"""

from __future__ import annotations

import statistics
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from typing import Any

import polars as pl

ACWR_FRESH_BELOW = 0.8
ACWR_FATIGUED_ABOVE = 1.3
ACWR_HIGH_RISK_ABOVE = 1.5
FORM_FATIGUED_SHARE = -0.20  # Form below -20 % of chronic load.
RHR_RAISED_BPM = 5.0
RHR_BASELINE_DAYS = 28
RHR_MIN_VALUES = 7
RHR_MAX_AGE_DAYS = 3
HARD_RECOVERY_HOURS = 48
HARD_AGAIN_AFTER_DAYS = 3
MIN_HR_COVERAGE = 0.6
EASY_TARGET_SHARE = 0.8
BALANCE_DAYS = 28

STATUS_TEXT = {
    "fresh": "Fresh",
    "normal": "Normal",
    "fatigued": "Fatigued",
    "high_risk": "High risk",
    "unknown": "Not enough data",
}


@dataclass
class RhrSignal:
    value: float | None = None
    day: date | None = None
    baseline: float | None = None
    values_in_baseline: int = 0

    @property
    def delta(self) -> float | None:
        if self.value is None or self.baseline is None:
            return None
        return self.value - self.baseline

    @property
    def raised(self) -> bool:
        return self.delta is not None and self.delta >= RHR_RAISED_BPM


@dataclass
class Assessment:
    status: str
    reasons: list[str] = field(default_factory=list)


@dataclass
class Recommendation:
    intensity: str  # "rest", "easy", "moderate", "hard"
    headline: str
    rule: str
    notes: list[str] = field(default_factory=list)


# ── Inputs ───────────────────────────────────────────────────────────────────


def _rhr_series(daily: pl.DataFrame) -> list[tuple[date, float]]:
    if "resting_hr" not in daily.columns or daily.height == 0:
        return []
    rows = daily.select("date", "resting_hr").drop_nulls().sort("date")
    return [(d, float(v)) for d, v in rows.iter_rows()]


def _baseline(series: list[tuple[date, float]], before: date) -> tuple[float | None, int]:
    """Median resting HR of the 28 days before `before`, if it has enough values."""
    window = [v for d, v in series if before - timedelta(days=RHR_BASELINE_DAYS) <= d < before]
    if len(window) < RHR_MIN_VALUES:
        return None, len(window)
    return statistics.median(window), len(window)


def rhr_signal(daily: pl.DataFrame, as_of: date) -> RhrSignal:
    """The latest resting HR (at most 3 days old) against its 28-day median."""
    series = _rhr_series(daily)
    recent = [(d, v) for d, v in series if as_of - timedelta(days=RHR_MAX_AGE_DAYS) <= d <= as_of]
    if not recent:
        return RhrSignal()
    day, value = recent[-1]
    baseline, count = _baseline(series, day)
    return RhrSignal(value=value, day=day, baseline=baseline, values_in_baseline=count)


def rhr_raised_days(daily: pl.DataFrame, as_of: date, days: int = 3) -> bool:
    """True if resting HR was raised on each of the last `days` consecutive days."""
    series = _rhr_series(daily)
    values = dict(series)
    for offset in range(days):
        day = as_of - timedelta(days=offset)
        if day not in values:
            return False
        baseline, _ = _baseline(series, day)
        if baseline is None or values[day] - baseline < RHR_RAISED_BPM:
            return False
    return True


def last_hard_session(activities: pl.DataFrame) -> datetime | None:
    if "intensity_class" not in activities.columns or "start_time" not in activities.columns:
        return None
    hard = activities.filter(pl.col("intensity_class") == "hard")["start_time"].drop_nulls()
    if hard.len() == 0:
        return None
    latest = hard.max()
    if isinstance(latest, datetime) and latest.tzinfo is None:
        latest = latest.replace(tzinfo=timezone.utc)
    return latest  # type: ignore[return-value]


def hours_since(moment: datetime | None, now: datetime) -> float | None:
    return None if moment is None else (now - moment).total_seconds() / 3600


def hr_coverage(activities: pl.DataFrame, as_of: date, days: int = BALANCE_DAYS) -> tuple[int, int]:
    """(activities with heart-rate based intensity, all activities) in the last `days` days."""
    if "intensity_class" not in activities.columns:
        return 0, 0
    recent = activities.filter(pl.col("start_date_local").is_between(
        as_of - timedelta(days=days - 1), as_of))
    known = recent.filter(pl.col("intensity_class").fill_null("unknown") != "unknown").height
    return known, recent.height


# ── Status ───────────────────────────────────────────────────────────────────


def assess(load: dict[str, Any] | None, rhr: RhrSignal) -> Assessment:
    """fresh / normal / fatigued / high_risk, with the reasons that decided it."""
    if load is None or load.get("acwr") is None:
        return Assessment("unknown", ["ACWR needs 28 days of training history."])
    acwr = float(load["acwr"])
    chronic = float(load.get("chronic") or 0.0)
    form = float(load.get("form") or 0.0)
    rhr_text = (f"resting HR {rhr.value:.0f} bpm is {rhr.delta:+.0f} against its 28-day median "
                f"{rhr.baseline:.0f}" if rhr.delta is not None else None)

    if acwr > ACWR_HIGH_RISK_ABOVE:
        return Assessment("high_risk", [f"ACWR {acwr:.2f} is above {ACWR_HIGH_RISK_ABOVE}."])
    if acwr > ACWR_FATIGUED_ABOVE and rhr.raised:
        return Assessment("high_risk", [f"ACWR {acwr:.2f} is above {ACWR_FATIGUED_ABOVE}", f"and {rhr_text}."])
    reasons = []
    if acwr > ACWR_FATIGUED_ABOVE:
        reasons.append(f"ACWR {acwr:.2f} is above {ACWR_FATIGUED_ABOVE}.")
    if chronic > 0 and form < FORM_FATIGUED_SHARE * chronic:
        reasons.append(f"Form {form:+.0f} is below −20 % of chronic load ({chronic:.0f}).")
    if rhr.raised:
        reasons.append(f"The {rhr_text}.")
    if reasons:
        return Assessment("fatigued", reasons)
    if acwr < ACWR_FRESH_BELOW:
        return Assessment("fresh", [f"ACWR {acwr:.2f} is below {ACWR_FRESH_BELOW}: load is lower "
                                    "than you are used to."])
    return Assessment("normal", [f"ACWR {acwr:.2f} is within {ACWR_FRESH_BELOW}–{ACWR_FATIGUED_ABOVE}."])


# ── Balance and recommendation ──────────────────────────────────────────────


def balance(activities: pl.DataFrame, as_of: date, days: int = BALANCE_DAYS) -> pl.DataFrame:
    """Per sport and overall: easy, moderate, hard, unknown counts and the easy share (of known)."""
    schema = {"sport_group": pl.String, "easy": pl.Int64, "moderate": pl.Int64, "hard": pl.Int64,
              "unknown": pl.Int64, "easy_share": pl.Float64}
    if "intensity_class" not in activities.columns:
        return pl.DataFrame(schema=schema)
    recent = activities.filter(pl.col("start_date_local").is_between(
        as_of - timedelta(days=days - 1), as_of)).with_columns(
        pl.col("intensity_class").fill_null("unknown"))
    if recent.height == 0:
        return pl.DataFrame(schema=schema)
    rows = []
    groups = [("all", recent)] + [(g, recent.filter(pl.col("sport_group") == g))
                                  for g in sorted(set(recent["sport_group"].to_list()))]
    for group, part in groups:
        counts = {k: part.filter(pl.col("intensity_class") == k).height
                  for k in ("easy", "moderate", "hard", "unknown")}
        known = counts["easy"] + counts["moderate"] + counts["hard"]
        rows.append({"sport_group": group, **counts,
                     "easy_share": counts["easy"] / known if known else None})
    return pl.DataFrame(rows, schema=schema)


def recommend(assessment: Assessment, hours_since_hard: float | None,
              coverage: tuple[int, int], easy_share: float | None) -> Recommendation:
    """The first matching rule of docs/06-p4-design.md §4 decides."""
    known, total = coverage
    low_data = total > 0 and known / total < MIN_HR_COVERAGE
    notes = []
    if low_data:
        notes.append(f"Only {known} of {total} activities in the last 28 days have heart rate, "
                     "so load is understated; a hard session is not suggested on this basis.")
    if assessment.status == "high_risk":
        return Recommendation("rest", "Rest or a very easy session",
                              "Status is high risk: load is rising much faster than you are used to.", notes)
    if assessment.status == "fatigued":
        return Recommendation("easy", "Easy session", "Status is fatigued.", notes)
    if hours_since_hard is not None and hours_since_hard < HARD_RECOVERY_HOURS:
        return Recommendation("easy", "Easy session",
                              f"Your last hard session was {hours_since_hard:.0f} h ago "
                              f"(less than {HARD_RECOVERY_HOURS} h).", notes)
    rested = hours_since_hard is None or hours_since_hard >= HARD_AGAIN_AFTER_DAYS * 24
    if assessment.status == "fresh" and rested and not low_data:
        return Recommendation("hard", "A hard session is possible",
                              f"Status is fresh and your last hard session was more than "
                              f"{HARD_AGAIN_AFTER_DAYS} days ago.", notes)
    if easy_share is not None and easy_share < EASY_TARGET_SHARE:
        return Recommendation("easy", "Easy session",
                              f"Only {easy_share:.0%} of your sessions in the last 28 days were easy, "
                              f"below the {EASY_TARGET_SHARE:.0%} guideline.", notes)
    return Recommendation("moderate", "Moderate or easy session",
                          "No rule calls for rest or for a hard session.", notes)


def warnings(load: dict[str, Any] | None, rhr_raised_3_days: bool) -> list[str]:
    out = []
    if load is not None and load.get("acwr") is not None and load["acwr"] > ACWR_FATIGUED_ABOVE:
        out.append(f"Load is ramping up fast: ACWR {load['acwr']:.2f} is above "
                   f"{ACWR_FATIGUED_ABOVE} (Gabbett 2016).")
    if rhr_raised_3_days:
        out.append(f"Resting HR has been {RHR_RAISED_BPM:.0f} bpm or more above its baseline for "
                   "3 days in a row, a possible sign of fatigue or illness.")
    return out


def today(training_load: pl.DataFrame, daily: pl.DataFrame, activities: pl.DataFrame,
          now: datetime) -> dict[str, Any]:
    """Everything the Recommendations card and the Overview line need, for today."""
    from .overview_logic import latest_load

    as_of = now.date()
    load = latest_load(training_load) if training_load.height else None
    rhr = rhr_signal(daily, as_of)
    assessment = assess(load, rhr)
    since_hard = hours_since(last_hard_session(activities), now)
    coverage = hr_coverage(activities, as_of)
    mix = balance(activities, as_of)
    overall = mix.filter(pl.col("sport_group") == "all")
    easy_share = overall["easy_share"][0] if overall.height else None
    return {
        "load": load, "rhr": rhr, "assessment": assessment, "hours_since_hard": since_hard,
        "coverage": coverage, "balance": mix,
        "recommendation": recommend(assessment, since_hard, coverage, easy_share),
        "warnings": warnings(load, rhr_raised_days(daily, as_of)),
    }


# ── Recovery after hard sessions (FR-11.2) ──────────────────────────────────


def rhr_after_hard(activities: pl.DataFrame, daily: pl.DataFrame, since: date) -> pl.DataFrame:
    """For each hard session since `since`: resting HR the next day minus its 28-day baseline."""
    schema = {"date": pl.Date, "delta_bpm": pl.Float64}
    series = _rhr_series(daily)
    if not series or "intensity_class" not in activities.columns:
        return pl.DataFrame(schema=schema)
    values = dict(series)
    hard_days = sorted(set(activities.filter(
        (pl.col("intensity_class") == "hard") & (pl.col("start_date_local") >= since)
    )["start_date_local"].to_list()))
    rows = []
    for day in hard_days:
        next_day = day + timedelta(days=1)
        baseline, _ = _baseline(series, day)
        if next_day in values and baseline is not None:
            rows.append({"date": day, "delta_bpm": values[next_day] - baseline})
    return pl.DataFrame(rows, schema=schema)
