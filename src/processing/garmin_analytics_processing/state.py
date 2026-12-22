"""DynamoDB state for processing: run lock, last outcome, failed activities.

Uses the sync-state table with its own keys, so it never touches ingestion's
bookmark or lock.
"""

from __future__ import annotations

import time
from datetime import datetime, timezone
from typing import Any

import boto3
from botocore.exceptions import ClientError

from garmin_analytics_common.logging import get_logger

logger = get_logger(__name__)

LOCK_TTL_SECONDS = 960  # Longer than the 900 s Lambda timeout.


class ProcessingState:
    def __init__(self, table_name: str, region: str) -> None:
        self._table = boto3.resource("dynamodb", region_name=region).Table(table_name)

    def acquire_lock(self, run_id: str, ttl_seconds: int = LOCK_TTL_SECONDS) -> bool:
        now = int(time.time())
        try:
            self._table.put_item(
                Item={"pk": "PROCESSING_LOCK", "sk": "v1", "run_id": run_id,
                      "expires_at": now + ttl_seconds},
                ConditionExpression="attribute_not_exists(pk) OR expires_at < :now",
                ExpressionAttributeValues={":now": now},
            )
        except ClientError as exc:
            if exc.response["Error"]["Code"] == "ConditionalCheckFailedException":
                return False
            raise
        return True

    def release_lock(self, run_id: str) -> None:
        try:
            self._table.delete_item(
                Key={"pk": "PROCESSING_LOCK", "sk": "v1"},
                ConditionExpression="run_id = :run_id",
                ExpressionAttributeValues={":run_id": run_id},
            )
        except ClientError as exc:
            logger.warning("Could not release processing lock", error=exc.response["Error"]["Code"])

    def record_failure(self, activity_id: int, reason: str) -> None:
        """Activities that fail validation are listed for review (FR-3.3.3)."""
        self._table.put_item(
            Item={"pk": "PROCESSING_FAILED", "sk": str(activity_id), "reason": reason[:1000],
                  "recorded_at": datetime.now(timezone.utc).isoformat()}
        )

    def record_outcome(self, outcome: dict[str, Any], pk: str = "PROCESSING") -> None:
        """Record the latest run under `pk`/last_run ("PROCESSING" or "COMPACTION")."""
        item = {"pk": pk, "sk": "last_run",
                "recorded_at": datetime.now(timezone.utc).isoformat()}
        item.update({k: v for k, v in outcome.items() if isinstance(v, (str, int, bool))})
        self._table.put_item(Item=item)
