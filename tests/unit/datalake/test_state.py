"""Sync status and the 'Sync now' request, with fake DynamoDB and EventBridge."""
from __future__ import annotations

import json
from decimal import Decimal
from typing import Any

import pytest

pytest.importorskip("boto3")

from garmin_analytics_datalake.config import DashboardConfig  # noqa: E402
from garmin_analytics_datalake.state import EVENT_SOURCE, StateClient  # noqa: E402


class FakeTable:
    def __init__(self, items: dict[tuple[str, str], dict[str, Any]] | None = None) -> None:
        self.items = items or {}
        self.put: list[dict[str, Any]] = []
        self.query_result: list[dict[str, Any]] = []

    def get_item(self, Key: dict[str, str]) -> dict[str, Any]:  # noqa: N803
        item = self.items.get((Key["pk"], Key["sk"]))
        return {"Item": item} if item else {}

    def query(self, **_: Any) -> dict[str, Any]:
        return {"Items": self.query_result}

    def put_item(self, Item: dict[str, Any]) -> None:  # noqa: N803
        self.put.append(Item)


class FakeDynamo:
    def __init__(self, tables: dict[str, FakeTable]) -> None:
        self.tables = tables

    def Table(self, name: str) -> FakeTable:  # noqa: N802
        return self.tables[name]


class FakeEvents:
    def __init__(self, failed: int = 0) -> None:
        self.entries: list[dict[str, Any]] = []
        self._failed = failed

    def put_events(self, Entries: list[dict[str, Any]]) -> dict[str, int]:  # noqa: N803
        self.entries.extend(Entries)
        return {"FailedEntryCount": self._failed}


def _client(state: FakeTable, requests: FakeTable, events: FakeEvents,
            overrides: FakeTable | None = None, settings: FakeTable | None = None) -> StateClient:
    config = DashboardConfig(lake_bucket="b")
    dynamo = FakeDynamo({config.sync_state_table: state, config.sync_requests_table: requests,
                         config.overrides_table: overrides or FakeTable(),
                         config.settings_table: settings or FakeTable()})
    return StateClient(config, dynamo, events)


class OverridesTable(FakeTable):
    """Keeps items by key, pages query results two at a time like DynamoDB would."""

    def put_item(self, Item: dict[str, Any]) -> None:  # noqa: N803
        self.items[(Item["pk"], Item["sk"])] = Item

    def delete_item(self, Key: dict[str, str]) -> None:  # noqa: N803
        self.items.pop((Key["pk"], Key["sk"]), None)

    def query(self, **kwargs: Any) -> dict[str, Any]:
        rows = sorted(self.items.values(), key=lambda i: i["sk"])
        start = kwargs.get("ExclusiveStartKey", {}).get("index", 0)
        page = {"Items": rows[start:start + 2]}
        if start + 2 < len(rows):
            page["LastEvaluatedKey"] = {"index": start + 2}
        return page


class TestOverrides:
    def test_save_read_and_delete(self) -> None:
        table = OverridesTable()
        client = _client(FakeTable(), FakeTable(), FakeEvents(), table)
        client.save_override(571545512, False, "cycling", "a ride tagged as a run")
        client.save_override(42, True, None)
        client.save_override(43, True, None)
        found = {o["activity_id"]: o for o in client.overrides()}  # Spans two pages.
        assert set(found) == {42, 43, 571545512}
        assert found[571545512]["sport_group"] == "cycling"
        assert found[42]["exclude_from_records"] is True and found[42]["sport_group"] is None
        client.delete_override(43)
        assert {o["activity_id"] for o in client.overrides()} == {42, 571545512}

    def test_a_correction_that_changes_nothing_is_removed(self) -> None:
        table = OverridesTable()
        client = _client(FakeTable(), FakeTable(), FakeEvents(), table)
        client.save_override(42, True, None)
        client.save_override(42, False, None)
        assert client.overrides() == []


def test_sync_status_converts_decimals_and_handles_missing_items() -> None:
    state = FakeTable(
        {("PROCESSING", "last_run"): {"processed": Decimal("17"), "duration_s": Decimal("1.5")}}
    )
    state.query_result = [{"pk": "PROCESSING_FAILED", "sk": "42", "reason": "bad"}]
    status = _client(state, FakeTable(), FakeEvents()).sync_status()
    assert status["processing"] == {"processed": 17, "duration_s": 1.5}
    assert isinstance(status["processing"]["processed"], int)
    assert status["ingestion"] is None
    assert status["compaction"] is None
    assert status["bookmark"] is None
    assert status["failed_activities"][0]["sk"] == "42"


def test_request_sync_records_the_request_and_sends_the_event() -> None:
    requests, events = FakeTable(), FakeEvents()
    request_id = _client(FakeTable(), requests, events).request_sync()

    assert requests.put[0]["pk"] == f"REQUEST#{request_id}"
    assert requests.put[0]["ttl_epoch"] > 0
    entry = events.entries[0]
    assert entry["Source"] == EVENT_SOURCE == "garmin-analytics.ui"
    assert entry["DetailType"] == "SyncRequested"
    assert json.loads(entry["Detail"]) == {"request_id": request_id}


class SettingsTable(FakeTable):
    def put_item(self, Item: dict[str, Any]) -> None:  # noqa: N803
        self.items[(Item["pk"], Item["sk"])] = Item


def test_settings_round_trip_with_decimals() -> None:
    table = SettingsTable()
    client = _client(FakeTable(), FakeTable(), FakeEvents(), settings=table)
    assert client.settings() == {}
    client.save_settings({"zone_mode": "custom", "custom_floors": [100, 140, 147, 155, 164],
                          "hard_share_z45": 0.15, "hr_max": None})
    stored = table.items[("settings", "v1")]
    assert stored["hard_share_z45"] == Decimal("0.15") and "hr_max" not in stored
    settings = client.settings()
    assert settings["custom_floors"] == [100, 140, 147, 155, 164]
    assert settings["hard_share_z45"] == 0.15 and settings["zone_mode"] == "custom"


def test_request_recompute_sends_the_scope() -> None:
    events = FakeEvents()
    client = _client(FakeTable(), FakeTable(), events)
    client.request_recompute("changed")
    assert events.entries[0]["DetailType"] == "RecomputeRequested"
    assert json.loads(events.entries[0]["Detail"]) == {"scope": "changed"}
    with pytest.raises(ValueError):
        client.request_recompute("everything")


def test_request_sync_fails_loudly_when_eventbridge_rejects_it() -> None:
    client = _client(FakeTable(), FakeTable(), FakeEvents(failed=1))
    with pytest.raises(RuntimeError, match="rejected"):
        client.request_sync()
