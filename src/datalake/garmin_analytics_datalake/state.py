"""Operational state in DynamoDB, and the events the dashboard sends."""

from __future__ import annotations

import json
import time
import uuid
from datetime import datetime, timezone
from decimal import Decimal
from typing import Any

from boto3.dynamodb.conditions import Key

from .config import DashboardConfig

EVENT_SOURCE = "garmin-analytics.ui"
REQUEST_TTL_SECONDS = 24 * 3600
OVERRIDES_PK = "OVERRIDES"
SETTINGS_KEY = {"pk": "settings", "sk": "v1"}  # Read by processing (settings.py) too.


def _plain(value: Any) -> Any:
    """DynamoDB returns Decimal; convert to int or float for display."""
    if isinstance(value, Decimal):
        return int(value) if value == value.to_integral_value() else float(value)
    if isinstance(value, dict):
        return {k: _plain(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_plain(v) for v in value]
    return value


class StateClient:
    def __init__(self, config: DashboardConfig, dynamodb: Any, events: Any) -> None:
        self._state = dynamodb.Table(config.sync_state_table)
        self._requests = dynamodb.Table(config.sync_requests_table)
        self._overrides = dynamodb.Table(config.overrides_table)
        self._settings = dynamodb.Table(config.settings_table)
        self._events = events

    # ── Activity corrections (FR-13.3) ───────────────────────────────────────
    # All in one partition (pk "OVERRIDES", sk = activity id), so a single Query
    # returns them all; the dashboard role has no Scan permission.

    def overrides(self) -> list[dict[str, Any]]:
        """Every activity correction: activity_id, exclude_from_records, sport_group, note."""
        items: list[dict[str, Any]] = []
        kwargs: dict[str, Any] = {"KeyConditionExpression": Key("pk").eq(OVERRIDES_PK)}
        while True:
            page = self._overrides.query(**kwargs)
            items += page.get("Items", [])
            if "LastEvaluatedKey" not in page:
                break
            kwargs["ExclusiveStartKey"] = page["LastEvaluatedKey"]
        return [
            {
                "activity_id": int(item["sk"]),
                "exclude_from_records": bool(item.get("exclude_from_records", False)),
                "sport_group": item.get("sport_group") or None,
                "note": item.get("note") or "",
                "updated_at": item.get("updated_at"),
            }
            for item in items
        ]

    def save_override(self, activity_id: int, exclude_from_records: bool,
                      sport_group: str | None, note: str = "") -> None:
        """Store a correction, or remove it when it no longer changes anything."""
        if not exclude_from_records and not sport_group:
            self.delete_override(activity_id)
            return
        item: dict[str, Any] = {
            "pk": OVERRIDES_PK, "sk": str(int(activity_id)),
            "exclude_from_records": bool(exclude_from_records),
            "note": note.strip()[:500],
            "updated_at": datetime.now(tz=timezone.utc).isoformat(),
        }
        if sport_group:
            item["sport_group"] = sport_group
        self._overrides.put_item(Item=item)

    def delete_override(self, activity_id: int) -> None:
        self._overrides.delete_item(Key={"pk": OVERRIDES_PK, "sk": str(int(activity_id))})

    # ── Settings (FR-15.4) ───────────────────────────────────────────────────

    def settings(self) -> dict[str, Any]:
        """The stored settings item without its keys ({} when nothing is saved)."""
        item = self._settings.get_item(Key=SETTINGS_KEY).get("Item") or {}
        return {k: _plain(v) for k, v in item.items() if k not in ("pk", "sk")}

    def save_settings(self, values: dict[str, Any]) -> None:
        """Replace the settings. Floats are stored as Decimal, as DynamoDB requires."""
        item: dict[str, Any] = {**SETTINGS_KEY,
                                "updated_at": datetime.now(tz=timezone.utc).isoformat()}
        for key, value in values.items():
            if value is not None:
                item[key] = _decimal(value)
        self._settings.put_item(Item=item)

    def request_recompute(self, scope: str) -> None:
        """Ask processing to run: scope "all" re-processes every activity (after a settings
        change), "changed" only the activities whose correction changed."""
        if scope not in ("all", "changed"):
            raise ValueError(f"unknown scope {scope!r}")
        response = self._events.put_events(Entries=[{
            "Source": EVENT_SOURCE, "DetailType": "RecomputeRequested",
            "Detail": json.dumps({"scope": scope}),
        }])
        if response.get("FailedEntryCount", 0):
            raise RuntimeError(f"EventBridge rejected the recompute request: {response}")

    def sync_status(self) -> dict[str, Any]:
        """Last ingestion and processing runs, the sync bookmark and failed activities.

        Each part is None (or empty) when nothing has been recorded yet.
        """
        failed = self._state.query(KeyConditionExpression=Key("pk").eq("PROCESSING_FAILED"))
        return {
            "bookmark": self._item("BOOKMARK", "v1"),
            "ingestion": self._item("INGESTION", "last_run"),
            "processing": self._item("PROCESSING", "last_run"),
            "compaction": self._item("COMPACTION", "last_run"),
            "failed_activities": [_plain(i) for i in failed.get("Items", [])],
        }

    def _item(self, pk: str, sk: str) -> dict[str, Any] | None:
        item = self._state.get_item(Key={"pk": pk, "sk": sk}).get("Item")
        return _plain(item) if item else None

    def request_sync(self) -> str:
        """Ask for an incremental sync now. Returns the request id."""
        request_id = str(uuid.uuid4())
        self._requests.put_item(
            Item={
                "pk": f"REQUEST#{request_id}",
                "sk": "v1",
                "requested_at": datetime.now(tz=timezone.utc).isoformat(),
                "ttl_epoch": int(time.time()) + REQUEST_TTL_SECONDS,
            }
        )
        response = self._events.put_events(
            Entries=[
                {
                    "Source": EVENT_SOURCE,
                    "DetailType": "SyncRequested",
                    "Detail": json.dumps({"request_id": request_id}),
                }
            ]
        )
        if response.get("FailedEntryCount", 0):
            raise RuntimeError(f"EventBridge rejected the sync request: {response}")
        return request_id


def _decimal(value: Any) -> Any:
    """DynamoDB rejects floats: store them as Decimal."""
    if isinstance(value, bool) or isinstance(value, (int, str)):
        return value
    if isinstance(value, float):
        return Decimal(str(value))
    if isinstance(value, (list, tuple)):
        return [_decimal(v) for v in value]
    return value
