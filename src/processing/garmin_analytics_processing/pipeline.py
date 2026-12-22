"""One processing run: daily metrics, Stage A + B for changed activities, then Stage C.

A run stops starting new activities when the Lambda's remaining time drops
below the configured margin. It then reports how many activities remain, and
the handler starts a continuation run. Stage C runs only when nothing remains,
so aggregates are always computed from a complete set.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from datetime import date, datetime, timedelta, timezone
from typing import Any

from pydantic import ValidationError

from garmin_analytics_analytics.trimp import FEMALE, MALE
from garmin_analytics_common.logging import get_logger

from .config import ProcessingConfig
from .context import DEFAULT_HR_MAX, ActivityContext, RestingHrLookup, zones_resting_hr
from .daily import flatten_daily
from .lake import Lake
from .raw_store import RawActivity, RawStore
from .settings import ProcessingSettings
from .stage_a import ProcessedActivity, process_activity
from .stage_c import MIN_VALID_DATE, join_metrics, training_load_rows, volume_rows
from .state import ProcessingState

logger = get_logger(__name__)


class Pipeline:
    def __init__(
        self,
        config: ProcessingConfig,
        store: RawStore,
        lake: Lake,
        state: ProcessingState,
        remaining_ms: Callable[[], int],
        settings: ProcessingSettings | None = None,
        sport_overrides: dict[int, str] | None = None,
    ) -> None:
        self._config = config
        self._store = store
        self._lake = lake
        self._state = state
        self._remaining_ms = remaining_ms
        self._settings = settings or ProcessingSettings()
        self._sport_overrides = sport_overrides or {}

    def _fingerprint(self, activity: RawActivity) -> str:
        """Raw files, plus the sport correction if any: changing a correction re-processes it."""
        override = self._sport_overrides.get(activity.activity_id)
        return activity.fingerprint if override is None else f"{activity.fingerprint}|sport={override}"

    def run(self, mode: str) -> dict[str, Any]:
        started = time.monotonic()
        index = self._store.load_index()
        if mode == "recompute":
            # Settings changed: reprocess every activity from raw.
            index["activities"] = {}
            index["daily_last_modified"] = ""
            self._store.save_index(index)

        daily_rows, daily_rebuilt = self._daily_metrics(index)
        raw = self._store.list_activities()
        processed_ids = index["activities"]
        todo = sorted(
            (a for a in raw.values() if processed_ids.get(str(a.activity_id)) != self._fingerprint(a)),
            key=lambda a: a.activity_id,
            reverse=True,  # Newest first: recent data is ready soonest.
        )
        logger.info("Processing plan", mode=mode, activities_total=len(raw), todo=len(todo),
                    daily_rebuilt=daily_rebuilt)

        ctx = self._context(daily_rows)
        processed, failed = 0, 0
        batch: list[tuple[str, str, ProcessedActivity]] = []
        for activity in todo:
            if self._remaining_ms() < self._config.stop_when_remaining_ms:
                break
            try:
                metadata, data = self._store.read_activity(activity)
                result = process_activity(metadata, data, ctx)
            except ValidationError as exc:
                self._state.record_failure(activity.activity_id, f"validation: {exc}")
                processed_ids[str(activity.activity_id)] = self._fingerprint(activity)
                failed += 1
                continue
            self._store.write_validated(
                result.activity["start_date_local"], activity.activity_id,
                {**result.activity, **result.metrics}, result.samples,
            )
            batch.append((str(activity.activity_id), self._fingerprint(activity), result))
            processed += 1
            if len(batch) >= self._config.batch_size:
                self._commit(batch, index)
                batch = []
        if batch:
            self._commit(batch, index)
        self._store.save_index(index)

        remaining = len(todo) - processed - failed
        aggregated = False
        if remaining == 0 and (todo or daily_rebuilt or mode == "recompute"):
            self._stage_c()
            aggregated = True

        outcome = {
            "mode": mode, "processed": processed, "failed": failed, "remaining": remaining,
            "aggregates_rebuilt": aggregated, "daily_rebuilt": daily_rebuilt,
            "duration_s": int(time.monotonic() - started),
        }
        self._state.record_outcome(outcome)
        logger.info("Processing run finished", **outcome)
        return outcome

    # ── Steps ───────────────────────────────────────────────────────────────

    def _daily_metrics(self, index: dict[str, Any]) -> tuple[list[dict[str, Any]], bool]:
        keys, latest = self._store.daily_keys()
        if latest and latest == index.get("daily_last_modified"):
            return self._lake.read("daily_metrics", ("date", "resting_hr")), False
        windows = [self._store.read_json(k) for k in keys]
        rows = flatten_daily(windows)
        self._lake.overwrite("daily_metrics", rows)
        index["daily_last_modified"] = latest
        logger.info("Daily metrics rebuilt", windows=len(windows), days=len(rows))
        return rows, True

    def _context(self, daily_rows: list[dict[str, Any]]) -> ActivityContext:
        zones = self._store.read_zones()
        resting = {r["date"]: r["resting_hr"] for r in daily_rows if r.get("resting_hr")}
        coefficients = FEMALE if self._config.trimp_sex.lower() == "female" else MALE
        return ActivityContext(
            zones_response=zones,
            resting_hr=RestingHrLookup(resting, zones_resting_hr(zones)),
            fallback_hr_max=self._fallback_hr_max(),
            trimp_coefficients=coefficients,
            settings=self._settings,
            sport_overrides=self._sport_overrides,
        )

    def _fallback_hr_max(self) -> int:
        """Highest max HR of the last 12 months, used only without Garmin zones."""
        cutoff = date.today() - timedelta(days=365)
        try:
            rows = self._lake.read("activities", ("start_date_local", "max_hr"))
        except Exception:  # noqa: BLE001 - first run: table may be empty or missing.
            return DEFAULT_HR_MAX
        recent = [r["max_hr"] for r in rows if r["max_hr"] and r["start_date_local"] >= cutoff]
        return int(max(recent)) if recent else DEFAULT_HR_MAX

    def _commit(self, batch: list[tuple[str, str, ProcessedActivity]], index: dict[str, Any]) -> None:
        """Stage B: write a batch to the curated tables, then mark it processed."""
        ids = [int(activity_id) for activity_id, _, _ in batch]
        self._lake.replace_activities("activities", [r.activity for _, _, r in batch], ids)
        self._lake.replace_activities("activity_metrics", [r.metrics for _, _, r in batch], ids)
        samples = [s for _, _, r in batch for s in r.samples]
        self._lake.replace_activities("activity_streams", samples, ids)
        for activity_id, fingerprint, _ in batch:
            index["activities"][activity_id] = fingerprint
        self._store.save_index(index)  # Progress survives a timeout.
        logger.info("Batch committed", activities=len(batch), samples=len(samples))

    def _stage_c(self) -> None:
        activities = self._lake.read(
            "activities",
            ("activity_id", "start_date_local", "sport_group", "distance_m", "duration_s",
             "elevation_gain_m", "calories", "deleted"),
        )
        metrics = self._lake.read("activity_metrics", ("activity_id", "trimp"))
        joined = join_metrics(activities, metrics)
        invalid_dates = [
            a["activity_id"] for a in activities
            if not a.get("deleted") and a["start_date_local"] < MIN_VALID_DATE
        ]
        if invalid_dates:
            logger.warning("Activities with invalid dates left out of aggregates",
                           activity_ids=invalid_dates, before=MIN_VALID_DATE.isoformat())
        today = datetime.now(timezone.utc).date()
        self._lake.overwrite("volume", volume_rows(joined))
        self._lake.overwrite("training_load", training_load_rows(joined, today))
        logger.info("Aggregates rebuilt", activities=len(joined))
