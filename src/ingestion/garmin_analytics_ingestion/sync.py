"""Core sync orchestration.

SyncOrchestrator coordinates:
1. Reading the sync bookmark from DynamoDB.
2. Fetching activities from Garmin Connect (backfill or incremental).
3. Writing raw files + metadata to the S3 raw zone.
4. Fetching daily metrics for the relevant date window.
5. Writing the sync manifest (triggers processing Lambda).
6. Updating the DynamoDB bookmark on success.

Idempotency: each activity file is written only if it does not already exist
in S3 (checked via HEAD before PUT), so re-running a sync never duplicates.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from datetime import date, datetime, timedelta, timezone
from typing import Any

from garmin_analytics_common.exceptions import (
    GarminApiError,
    GarminEndpointChangedError,
)
from garmin_analytics_common.logging import get_logger

from .bookmark import EPOCH, SyncBookmark
from .config import IngestionConfig
from .garmin_client import DAILY_RANGE_ENDPOINTS, GarminClient
from .s3_writer import S3RawWriter

logger = get_logger(__name__)

# Activities are fetched in pages of this size (Garmin Connect max is 100).
_PAGE_SIZE = 100

# Daily metrics are fetched in fixed windows. 28 days is the shortest range
# limit observed on these endpoints, so no window should be rejected as too
# long. The grid is anchored on a fixed date, so each window always has the
# same start date and S3 key across runs.
DAILY_WINDOW_DAYS = 28
_WINDOW_ANCHOR = date(2000, 1, 3)


def _window_starts(first: date, last: date) -> Iterator[date]:
    """Yield the start date of every window that overlaps [first, last]."""
    offset = (first - _WINDOW_ANCHOR).days // DAILY_WINDOW_DAYS
    start = _WINDOW_ANCHOR + timedelta(days=offset * DAILY_WINDOW_DAYS)
    while start <= last:
        yield start
        start += timedelta(days=DAILY_WINDOW_DAYS)


# Summary fields that change when the activity is edited in Garmin Connect
# (renamed, sport changed, trimmed, corrected elevation). Other fields are not
# compared, so harmless changes on Garmin's side do not cause re-processing.
_EDITABLE_FIELDS = (
    "activityName", "description", "startTimeLocal", "beginTimestamp", "distance", "duration",
    "movingDuration", "elevationGain", "elevationLoss", "averageHR", "maxHR", "calories",
    "averageSpeed",
)


def _editable(summary: dict[str, Any] | None) -> tuple[Any, ...]:
    summary = summary or {}
    sport = (summary.get("activityType") or {}).get("typeKey")
    return (sport, *(summary.get(field) for field in _EDITABLE_FIELDS))


def _activity_start(activity: dict[str, Any]) -> datetime | None:
    """Return the activity start time from startTimeLocal, else beginTimestamp.

    startTimeLocal has no timezone; it is treated as UTC for the raw-zone
    path only. beginTimestamp is epoch milliseconds (UTC).
    """
    raw = activity.get("startTimeLocal")
    if isinstance(raw, str) and raw:
        try:
            dt = datetime.fromisoformat(raw.replace("Z", "+00:00"))
            return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
        except ValueError:
            pass
    begin = activity.get("beginTimestamp")
    if isinstance(begin, (int, float)):
        return datetime.fromtimestamp(begin / 1000, tz=timezone.utc)
    return None


class SyncOrchestrator:
    """Orchestrates a full or incremental Garmin sync run.

    Args:
        config:         Ingestion configuration (from env vars).
        client:         Authenticated Garmin Connect client.
        writer:         S3 raw-zone writer.
        bookmark:       DynamoDB sync bookmark accessor.
    """

    def __init__(
        self,
        config: IngestionConfig,
        client: GarminClient,
        writer: S3RawWriter,
        bookmark: SyncBookmark,
    ) -> None:
        self._config = config
        self._client = client
        self._writer = writer
        self._bookmark = bookmark
        self._updated: list[str] = []
        recheck_days = getattr(config, "metadata_recheck_days", 0)
        self._recheck_from = datetime.now(tz=timezone.utc) - timedelta(days=recheck_days)

    def run(self, mode: str, run_id: str | None = None) -> dict[str, Any]:
        """Execute a sync run.

        Args:
            mode:   "backfill" | "incremental".  Backfill fetches all history;
                    incremental fetches from the last bookmark minus the overlap window.
            run_id: Optional UUID for this run (generated if not supplied).

        Returns:
            Summary dict with run_id, mode, activities_fetched, manifest_key, etc.

        Raises:
            GarminEndpointChangedError: If Garmin's API structure changed (FR-1.4).
            PartialSyncError:           If too many activities fail to abort the run.
        """
        run_id = run_id or str(uuid.uuid4())
        self._updated = []
        logger.info("Sync run started", run_id=run_id, mode=mode)

        # Determine the fetch window.
        bookmark_dt = self._bookmark.read()
        is_backfill = mode == "backfill" or bookmark_dt == EPOCH

        if is_backfill:
            since_dt: datetime | None = None
            mode = "backfill"
            logger.info("Running full historical backfill", run_id=run_id)
        else:
            # Go back far enough to see recent edits too (FR-2.2).
            since_dt = min(
                bookmark_dt - timedelta(days=self._config.incremental_overlap_days),
                self._recheck_from,
            )
            logger.info(
                "Running incremental sync",
                run_id=run_id,
                since=since_dt.isoformat(),
            )

        activities_synced: list[dict[str, Any]] = []
        failed_activity_ids: list[str] = []
        latest_activity_dt: datetime = bookmark_dt

        # ── Fetch activities ─────────────────────────────────────────────────
        offset = 0
        garmin_calls = 0
        skipped_existing = 0
        reached_end = False

        while True:
            page = self._client.get_activities(start=offset, limit=_PAGE_SIZE)
            if not page:
                reached_end = True
                break

            for activity in page:
                activity_id = str(activity.get("activityId", ""))
                activity_dt = _activity_start(activity)
                if activity_dt is None:
                    logger.warning(
                        "Could not parse activity start time",
                        activity_id=activity_id,
                        start_time_local=activity.get("startTimeLocal"),
                        begin_timestamp=activity.get("beginTimestamp"),
                    )
                    activity_dt = datetime.now(tz=timezone.utc)

                # Incremental: stop when we reach activities older than our window.
                if since_dt is not None and activity_dt < since_dt:
                    logger.info(
                        "Reached end of incremental window",
                        activity_id=activity_id,
                        activity_dt=activity_dt.isoformat(),
                    )
                    break

                activity_date = activity_dt.date()

                try:
                    downloaded = self._sync_single_activity(
                        activity_id=activity_id,
                        activity_date=activity_date,
                        metadata=activity,
                        recheck=activity_dt >= self._recheck_from,
                    )
                    if downloaded:
                        activities_synced.append(
                            {"activity_id": activity_id, "date": activity_date.isoformat()}
                        )
                    else:
                        skipped_existing += 1
                    if activity_dt > latest_activity_dt:
                        latest_activity_dt = activity_dt
                except GarminEndpointChangedError:
                    raise  # Always fatal — re-raise immediately.
                except Exception as exc:
                    logger.error(
                        "Failed to sync activity",
                        activity_id=activity_id,
                        error_type=type(exc).__name__,
                        error=str(exc),
                    )
                    failed_activity_ids.append(activity_id)
                    downloaded = True  # It cost a Garmin call.

                # Only Garmin downloads count toward the cap. Activities already
                # in S3 cost one S3 HEAD, so a repeat backfill moves past them and
                # makes progress instead of stopping at the same point every run.
                if downloaded:
                    garmin_calls += 1
                if garmin_calls >= self._config.max_activities_per_invocation:
                    logger.info(
                        "Max downloads per invocation reached, run backfill again",
                        run_id=run_id,
                        downloads=garmin_calls,
                    )
                    break

            else:
                # Inner loop did not break: advance to the next page.
                offset += _PAGE_SIZE
                if len(page) < _PAGE_SIZE:
                    reached_end = True  # Last page.
                    break
                continue
            break  # Inner loop broke early (cap or end of incremental window).

        # ── Retry failed downloads (weekly, incremental runs only) ───────────
        retry = self._retry_missing_files() if mode == "incremental" else {"due": False}

        # ── Fetch daily metrics ───────────────────────────────────────────────
        # Incremental runs refresh only the recent windows. Backfill also
        # fills history back to the oldest stored activity.
        today = datetime.now(tz=timezone.utc).date()
        recent_start = today - timedelta(days=self._config.daily_metrics_overlap_days)
        history_start = recent_start
        if mode == "backfill":
            history_start = min(self._writer.oldest_activity_date() or recent_start, recent_start)
        daily = self._sync_daily_history(history_start, today, recent_start)

        # ── HR zones (used by processing for zone time and TRIMP) ────────────
        zones_stored = False
        try:
            self._writer.write_profile("heart_rate_zones", self._client.get_heart_rate_zones())
            zones_stored = True
        except GarminEndpointChangedError:
            raise
        except GarminApiError as exc:
            logger.warning("Could not fetch HR zones", status=exc.status_code)

        # ── Write manifest ────────────────────────────────────────────────────
        activities_complete = reached_end and not failed_activity_ids
        backfill_complete = mode == "backfill" and activities_complete and daily["complete"]
        if mode == "backfill":
            logger.info(
                "Backfill progress",
                run_id=run_id,
                downloaded=len(activities_synced),
                skipped_existing=skipped_existing,
                failed=len(failed_activity_ids),
                activities_complete=activities_complete,
                daily_history_from=history_start.isoformat(),
                daily_calls=daily["calls"],
                daily_failures=daily["failures"],
                daily_history_complete=daily["complete"],
                backfill_complete=backfill_complete,
            )

        manifest: dict[str, Any] = {
            "run_id": run_id,
            "mode": mode,
            "activities_fetched": len(activities_synced),
            "activities_skipped_existing": skipped_existing,
            "activities_updated": list(self._updated),
            "missing_files_retry": retry,
            "activities_complete": activities_complete,
            "backfill_complete": backfill_complete,
            "failed_activity_ids": failed_activity_ids,
            "daily_keys_written": daily["keys"],
            "daily_history_complete": daily["complete"],
            "heart_rate_zones_stored": zones_stored,
            "latest_activity_dt": latest_activity_dt.isoformat(),
        }
        manifest_key = self._writer.write_manifest(run_id, manifest)

        # ── Update bookmark ───────────────────────────────────────────────────
        if activities_synced and latest_activity_dt > bookmark_dt:
            self._bookmark.write(
                last_activity_dt=latest_activity_dt,
                run_id=run_id,
                mode=mode,
            )

        self._bookmark.record_run_outcome(
            run_id=run_id,
            success=not failed_activity_ids,
            activities_fetched=len(activities_synced),
            mode=mode,
            failed=len(failed_activity_ids),
        )

        logger.info(
            "Sync run completed",
            run_id=run_id,
            activities_fetched=len(activities_synced),
            failed=len(failed_activity_ids),
            manifest_key=manifest_key,
        )
        return manifest

    def _retry_missing_files(self) -> dict[str, Any]:
        """Download again the files that failed before, at most every N days.

        After `retry_missing_max_attempts` failures the activity gets the
        'no file' marker, so it is not tried again and keeps its summary.
        A failure here never fails the sync.
        """
        every = timedelta(days=getattr(self._config, "retry_missing_every_days", 7))
        max_attempts = int(getattr(self._config, "retry_missing_max_attempts", 5))
        now = datetime.now(tz=timezone.utc)
        last = self._bookmark.get_state("DOWNLOAD_RETRY", "last_run")
        if last and last.get("at") and now - datetime.fromisoformat(str(last["at"])) < every:
            return {"due": False}

        missing = self._writer.activities_without_file()
        recovered, failed, given_up = [], [], []
        for activity_id, month in missing:
            state = self._bookmark.get_state("DOWNLOAD_RETRY", str(activity_id)) or {}
            attempts = int(state.get("attempts", 0)) + 1
            try:
                data = self._client.download_activity_file(activity_id)
            except GarminEndpointChangedError:
                raise
            except GarminApiError as exc:
                if exc.status_code == 404 or attempts >= max_attempts:
                    self._writer.write_activity_file(activity_id, month, "nofile", b"")
                    self._bookmark.delete_state("DOWNLOAD_RETRY", str(activity_id))
                    given_up.append(activity_id)
                    logger.warning("Download given up, activity kept as summary only",
                                   activity_id=activity_id, attempts=attempts,
                                   status=exc.status_code)
                else:
                    self._bookmark.put_state("DOWNLOAD_RETRY", str(activity_id),
                                             attempts=attempts, last_status=exc.status_code or 0,
                                             last_at=now.isoformat())
                    failed.append(activity_id)
                continue
            self._writer.write_activity_file(activity_id, month, "zip", data)
            self._bookmark.delete_state("DOWNLOAD_RETRY", str(activity_id))
            recovered.append(activity_id)
            logger.info("Failed download recovered", activity_id=activity_id, attempts=attempts)

        self._bookmark.put_state("DOWNLOAD_RETRY", "last_run", at=now.isoformat(),
                                 tried=len(missing))
        outcome = {"due": True, "tried": len(missing), "recovered": recovered,
                   "still_failing": failed, "given_up": given_up}
        logger.info("Failed downloads retried", **outcome)
        return outcome

    def _sync_single_activity(
        self,
        activity_id: str,
        activity_date: date,
        metadata: dict[str, Any],
        recheck: bool = False,
    ) -> bool:
        """Write metadata and the original file for one activity (idempotent).

        Skips anything already in S3.

        Args:
            activity_id:   Garmin activity ID string.
            activity_date: Date of the activity.
            metadata:      Raw Garmin API activity summary dict.

        Returns:
            True if a Garmin download was made, False if already stored.
        """
        meta_key = (
            f"raw/garmin/activities/"
            f"{activity_date.year:04d}/{activity_date.month:02d}"
            f"/{activity_id}/metadata.json"
        )
        if not self._writer.object_exists(meta_key):
            self._writer.write_activity_metadata(
                int(activity_id), activity_date, metadata
            )
        elif recheck and _editable(self._writer.read_json(meta_key)) != _editable(metadata):
            # Edited in Garmin Connect since it was stored: keep the new summary.
            # Its new ETag makes processing handle the activity again.
            self._writer.write_activity_metadata(int(activity_id), activity_date, metadata)
            self._updated.append(activity_id)
            logger.info("Activity summary changed in Garmin, stored again", activity_id=activity_id)
        else:
            logger.debug("Activity metadata already exists, skipping", activity_id=activity_id)

        # The Personal API returns the original activity file as a ZIP. It is
        # stored unmodified in the raw zone; extraction happens in processing.
        prefix = (
            f"raw/garmin/activities/"
            f"{activity_date.year:04d}/{activity_date.month:02d}/{activity_id}"
        )
        if self._writer.object_exists(f"{prefix}/activity.zip") or self._writer.object_exists(
            f"{prefix}/activity.nofile"
        ):
            logger.debug("Activity file already stored", activity_id=activity_id)
            return False
        try:
            data = self._client.download_activity_file(int(activity_id))
        except GarminApiError as exc:
            if exc.status_code == 404:
                # Manual or imported activities may have no original file. An
                # empty marker stops every later run from asking again.
                logger.warning("No original file for activity", activity_id=activity_id)
                self._writer.write_activity_file(int(activity_id), activity_date, "nofile", b"")
                return True
            raise
        self._writer.write_activity_file(int(activity_id), activity_date, "zip", data)
        return True

    def _sync_daily_history(
        self, first: date, today: date, recent_start: date
    ) -> dict[str, Any]:
        """Fetch daily metrics in fixed 28-day windows covering [first, today].

        A window ending before recent_start is final: stored once, then
        skipped. Windows overlapping the recent days are always re-fetched to
        absorb Garmin's retro-corrections (FR-3.2). Windows run newest first,
        so a run that hits its call limit has already stored recent history.
        """
        budget = self._config.max_daily_calls_per_invocation
        calls = 0
        failures = 0
        keys: list[str] = []
        complete = True

        for window_start in reversed(list(_window_starts(first, today))):
            window_end = window_start + timedelta(days=DAILY_WINDOW_DAYS - 1)
            is_recent = window_end >= recent_start
            fetch_end = min(window_end, today)  # Never ask for future dates.

            for metric in DAILY_RANGE_ENDPOINTS:
                key = self._writer.daily_range_key(metric, window_start)
                if not is_recent and self._writer.object_exists(key):
                    continue
                if calls >= budget:
                    logger.info("Daily metrics call limit reached, run backfill again")
                    return {"calls": calls, "failures": failures, "keys": keys, "complete": False}
                calls += 1
                try:
                    data = self._client.get_daily_range(metric, window_start, fetch_end)
                except GarminEndpointChangedError:
                    raise
                except GarminApiError as exc:
                    # Not stored, so the next backfill tries this window again.
                    logger.warning(
                        "Daily metric window failed",
                        metric=metric,
                        window_start=window_start.isoformat(),
                        status=exc.status_code,
                    )
                    failures += 1
                    complete = False
                    continue
                keys.append(self._writer.write_daily_range(metric, window_start, fetch_end, data))

        return {"calls": calls, "failures": failures, "keys": keys, "complete": complete}
