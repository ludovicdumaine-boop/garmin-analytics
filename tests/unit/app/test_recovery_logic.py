"""Recovery status and recommendation rules (needs polars)."""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone

import pytest

pl = pytest.importorskip("polars")

from dashboard_core import recovery_logic as logic  # noqa: E402

TODAY = date(2026, 12, 21)
NOW = datetime(2026, 12, 21, 12, tzinfo=timezone.utc)


def daily(values: dict[int, float]) -> "pl.DataFrame":
    """Resting HR by 'days before today'."""
    return pl.DataFrame({"date": [TODAY - timedelta(days=d) for d in values],
                         "resting_hr": list(values.values())},
                        schema={"date": pl.Date, "resting_hr": pl.Float64})


def steady(extra: dict[int, float] | None = None) -> "pl.DataFrame":
    values = {d: 50.0 for d in range(1, 29)}
    values.update(extra or {})
    return daily(values)


def load(acwr: float | None, chronic: float = 50.0, form: float = 0.0) -> dict:
    return {"date": TODAY, "acwr": acwr, "chronic": chronic, "form": form}


class TestRestingHr:
    def test_raised_against_the_median(self) -> None:
        signal = logic.rhr_signal(steady({0: 57.0}), TODAY)
        assert signal.baseline == 50.0 and signal.delta == 7.0 and signal.raised

    def test_too_few_values_give_no_baseline(self) -> None:
        signal = logic.rhr_signal(daily({0: 60.0, 3: 50.0, 9: 50.0}), TODAY)
        assert signal.baseline is None and not signal.raised

    def test_old_values_are_not_used(self) -> None:
        assert logic.rhr_signal(daily({5: 60.0}), TODAY).value is None

    def test_three_raised_days_in_a_row(self) -> None:
        raised = {d: 50.0 for d in range(3, 31)} | {0: 58.0, 1: 57.0, 2: 56.0}
        assert logic.rhr_raised_days(daily(raised), TODAY)
        raised[1] = 51.0
        assert not logic.rhr_raised_days(daily(raised), TODAY)


class TestStatus:
    calm = logic.RhrSignal()
    raised = logic.RhrSignal(value=58.0, baseline=50.0)

    @pytest.mark.parametrize(("acwr", "form", "rhr", "status"), [
        (1.6, 0.0, calm, "high_risk"),
        (1.4, 0.0, raised, "high_risk"),
        (1.4, 0.0, calm, "fatigued"),
        (1.0, -15.0, calm, "fatigued"),  # Form below -20 % of 50.
        (1.0, 0.0, raised, "fatigued"),
        (0.7, 0.0, calm, "fresh"),
        (1.0, 0.0, calm, "normal"),
    ])
    def test_rules(self, acwr: float, form: float, rhr: logic.RhrSignal, status: str) -> None:
        assert logic.assess(load(acwr, form=form), rhr).status == status

    def test_without_load_history(self) -> None:
        assert logic.assess(load(None), self.calm).status == "unknown"
        assert logic.assess(None, self.calm).status == "unknown"


class TestRecommendation:
    def a(self, status: str) -> logic.Assessment:
        return logic.Assessment(status)

    def test_high_risk_means_rest(self) -> None:
        assert logic.recommend(self.a("high_risk"), None, (10, 10), 0.9).intensity == "rest"

    def test_fatigued_means_easy(self) -> None:
        assert logic.recommend(self.a("fatigued"), 200.0, (10, 10), 0.9).intensity == "easy"

    def test_recent_hard_session_means_easy(self) -> None:
        rec = logic.recommend(self.a("fresh"), 30.0, (10, 10), 0.9)
        assert rec.intensity == "easy" and "30 h" in rec.rule

    def test_fresh_and_rested_allows_hard(self) -> None:
        assert logic.recommend(self.a("fresh"), 100.0, (10, 10), 0.9).intensity == "hard"

    def test_low_heart_rate_coverage_blocks_hard(self) -> None:
        rec = logic.recommend(self.a("fresh"), 100.0, (3, 10), 0.9)
        assert rec.intensity == "moderate" and rec.notes

    def test_too_few_easy_sessions_means_easy(self) -> None:
        assert logic.recommend(self.a("normal"), 100.0, (10, 10), 0.6).intensity == "easy"

    def test_otherwise_moderate(self) -> None:
        assert logic.recommend(self.a("normal"), 100.0, (10, 10), 0.85).intensity == "moderate"


def activities() -> "pl.DataFrame":
    rows = [
        (TODAY - timedelta(days=1), "running", "easy"),
        (TODAY - timedelta(days=2), "running", "hard"),
        (TODAY - timedelta(days=4), "cycling", "easy"),
        (TODAY - timedelta(days=5), "cycling", "unknown"),
        (TODAY - timedelta(days=40), "running", "hard"),
    ]
    return pl.DataFrame(
        [(d, datetime(d.year, d.month, d.day, 8), s, i) for d, s, i in rows], orient="row",
        schema={"start_date_local": pl.Date, "start_time": pl.Datetime, "sport_group": pl.String,
                "intensity_class": pl.String},
    )


def test_balance_over_28_days() -> None:
    mix = {r["sport_group"]: r for r in logic.balance(activities(), TODAY).to_dicts()}
    assert mix["all"]["easy"] == 2 and mix["all"]["hard"] == 1 and mix["all"]["unknown"] == 1
    assert mix["all"]["easy_share"] == pytest.approx(2 / 3)
    assert mix["cycling"]["easy_share"] == 1.0


def test_last_hard_session_and_coverage() -> None:
    hours = logic.hours_since(logic.last_hard_session(activities()), NOW)
    assert hours == pytest.approx(52.0)
    assert logic.hr_coverage(activities(), TODAY) == (3, 4)


def test_warnings() -> None:
    assert logic.warnings(load(1.4), False)
    assert len(logic.warnings(load(1.0), True)) == 1
    assert logic.warnings(load(1.0), False) == []


def test_rhr_after_hard_sessions() -> None:
    frame = logic.rhr_after_hard(activities(), steady({1: 56.0}), TODAY - timedelta(days=30))
    # The hard session 2 days ago; the next day (1 day ago) was 56 against a baseline of 50.
    assert frame["delta_bpm"].to_list() == [6.0]


def test_today_puts_it_together() -> None:
    training_load = pl.DataFrame({"date": [TODAY], "sport_group": ["all"], "acwr": [0.7],
                                  "chronic": [50.0], "form": [5.0]})
    result = logic.today(training_load, steady(), activities(), NOW)
    assert result["assessment"].status == "fresh"
    # Fresh, last hard session 52 h ago (not yet 3 days): the 80/20 rule decides (67 % easy).
    assert result["recommendation"].intensity == "easy"
