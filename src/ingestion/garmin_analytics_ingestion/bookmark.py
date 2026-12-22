"""Sync bookmark management via DynamoDB.

The sync bookmark is a DynamoDB item that records the latest successfully
synced activity timestamp.  The ingestion Lambda reads it on startup to
determine the incremental sync window, and writes it on completion.

Table schema (garmin-analytics-sync-state):
  pk (S): "BOOKMARK"
  sk (S): "v1"
  last_activity_start_time_utc (S): ISO-8601 UTC datetime of latest synced activity.
  last_run_id (S):   UUID of the last successful sync run.
  last_run_at (S):   ISO-8601 UTC timestamp of the last successful run.
  mode (S):          "backfill" | "incremental"
"""

from __future__ import annotations

import time
from datetime import datetime, timezone
from typing import Any

import boto3
from botocore.exceptions import ClientError

from garmin_analytics_common.exceptions import SyncBookmarkError
from garmin_analytics_common.logging import get_logger

logger = get_logger(__name__)

_PK = "BOOKMARK"
_SK = "v1"
_LOCK_PK = "RUN_LOCK"

# Longer than the Lambda timeout (900 s), so a live run never loses its lock.
LOCK_TTL_SECONDS = 960

# Sentinel: used when no bookmark exists (first run → full backfill).
EPOCH = datetime(2000, 1, 1, tzinfo=timezone.utc)


class SyncBookmark:
    """Read and write the sync bookmark from/to DynamoDB.

    Args:
        table_name: DynamoDB sync_state table name.
        region:     AWS region name.
    """

    def __init__(self, table_name: str, region: str) -> None:
        self._table = boto3.resource("dynamodb", region_name=region).Table(table_name)

    def read(self) -> datetime:
        """Return the timestamp of the last successfully synced activity.

        Returns:
            UTC datetime of the latest activity known to the platform.
            Returns EPOCH (2000-01-01) if no bookmark exists (triggers backfill).

        Raises:
            SyncBookmarkError: If DynamoDB returns an unexpected error.
        """
        try:
            response = self._table.get_item(Key={"pk": _PK, "sk": _SK})
        except ClientError as exc:
            raise SyncBookmarkError(
                f"Failed to read sync bookmark: {exc.response['Error']['Code']}"
            ) from exc

        item = response.get("Item")
        if not item:
            logger.info("No sync bookmark found — full backfill will run")
            return EPOCH

        raw: str = item.get("last_activity_start_time_utc", "")
        if not raw:
            logger.info("Bookmark item has no timestamp — full backfill will run")
            return EPOCH

        try:
            ts = datetime.fromisoformat(raw)
            if ts.tzinfo is None:
                ts = ts.replace(tzinfo=timezone.utc)
        except ValueError as exc:
            raise SyncBookmarkError(
                f"Bookmark timestamp is not valid ISO-8601: {raw!r}"
            ) from exc

        logger.info("Sync bookmark read", last_activity_start_time_utc=raw)
        return ts

    def write(
        self,
        last_activity_dt: datetime,
        run_id: str,
        mode: str,
    ) -> None:
        """Persist the sync bookmark after a successful run.

        Args:
            last_activity_dt: UTC datetime of the most recent activity synced.
            run_id:           UUID of the completed sync run.
            mode:             "backfill" | "incremental".

        Raises:
            SyncBookmarkError: If the DynamoDB write fails.
        """
        now = datetime.now(tz=timezone.utc).isoformat()
        item: dict[str, Any] = {
            "pk": _PK,
            "sk": _SK,
            "last_activity_start_time_utc": last_activity_dt.isoformat(),
            "last_run_id": run_id,
            "last_run_at": now,
            "mode": mode,
        }
        try:
            self._table.put_item(Item=item)
            logger.info(
                "Sync bookmark written",
                last_activity_start_time_utc=last_activity_dt.isoformat(),
                run_id=run_id,
                mode=mode,
            )
        except ClientError as exc:
            raise SyncBookmarkError(
                f"Failed to write sync bookmark: {exc.response['Error']['Code']}"
            ) from exc

    def record_run_outcome(
        self,
        run_id: str,
        success: bool,
        activities_fetched: int,
        error_message: str | None = None,
        mode: str | None = None,
        failed: int = 0,
    ) -> None:
        """Write a run-outcome item to the sync_state table (separate item per run).

        The newest run is also written under the fixed key INGESTION/last_run, so
        the dashboard can show it without scanning the table.

        Args:
            run_id:              UUID of the sync run.
            success:             Whether the run completed without errors.
            activities_fetched:  Number of activities downloaded this run.
            error_message:       Error detail if success is False.
            mode:                "backfill" or "incremental".
            failed:              Number of activities that failed this run.
        """
        item: dict[str, Any] = {
            "pk": f"RUN#{run_id}",
            "sk": "outcome",
            "run_id": run_id,
            "success": success,
            "activities_fetched": activities_fetched,
            "recorded_at": datetime.now(tz=timezone.utc).isoformat(),
        }
        if error_message:
            item["error_message"] = error_message[:1000]  # Cap to avoid DynamoDB item limits.

        latest: dict[str, Any] = {**item, "pk": "INGESTION", "sk": "last_run", "failed": failed}
        if mode:
            latest["mode"] = mode

        try:
            self._table.put_item(Item=item)
            self._table.put_item(Item=latest)
        except ClientError as exc:
            # Non-fatal — log and continue; the main bookmark write already succeeded.
            logger.warning(
                "Failed to record run outcome",
                run_id=run_id,
                error_code=exc.response["Error"]["Code"],
            )

    # ── Small state items (retry counters, last retry, compaction) ───────────

    def get_state(self, pk: str, sk: str) -> dict[str, Any] | None:
        return self._table.get_item(Key={"pk": pk, "sk": sk}).get("Item")

    def put_state(self, pk: str, sk: str, **attributes: Any) -> None:
        self._table.put_item(Item={"pk": pk, "sk": sk, **attributes})

    def delete_state(self, pk: str, sk: str) -> None:
        self._table.delete_item(Key={"pk": pk, "sk": sk})

    # ── Run lock ─────────────────────────────────────────────────────────────
    # Only one ingestion run may talk to Garmin at a time; parallel runs share
    # the account's rate limit and trigger HTTP 429. The lock expires after
    # LOCK_TTL_SECONDS so a crashed or timed-out run cannot block later runs.

    def acquire_run_lock(self, run_id: str, ttl_seconds: int) -> bool:
        """Take the run lock. Returns False if another live run holds it."""
        now = int(time.time())
        try:
            self._table.put_item(
                Item={
                    "pk": _LOCK_PK,
                    "sk": _SK,
                    "run_id": run_id,
                    "expires_at": now + ttl_seconds,
                },
                ConditionExpression="attribute_not_exists(pk) OR expires_at < :now",
                ExpressionAttributeValues={":now": now},
            )
        except ClientError as exc:
            if exc.response["Error"]["Code"] == "ConditionalCheckFailedException":
                return False
            raise SyncBookmarkError(
                f"Failed to acquire run lock: {exc.response['Error']['Code']}"
            ) from exc
        logger.info("Run lock acquired", run_id=run_id, ttl_seconds=ttl_seconds)
        return True

    def release_run_lock(self, run_id: str) -> None:
        """Release the run lock if this run still holds it."""
        try:
            self._table.delete_item(
                Key={"pk": _LOCK_PK, "sk": _SK},
                ConditionExpression="run_id = :run_id",
                ExpressionAttributeValues={":run_id": run_id},
            )
            logger.info("Run lock released", run_id=run_id)
        except ClientError as exc:
            # Not fatal: the lock expires on its own.
            logger.warning(
                "Could not release run lock",
                run_id=run_id,
                error_code=exc.response["Error"]["Code"],
            )
