"""Unit tests for the DynamoDB sync bookmark."""
from __future__ import annotations

from datetime import datetime, timezone
from unittest.mock import MagicMock, patch

import pytest
from botocore.exceptions import ClientError

from garmin_analytics_common.exceptions import SyncBookmarkError
from garmin_analytics_ingestion.bookmark import EPOCH, SyncBookmark


def _make_client_error(code: str) -> ClientError:
    return ClientError({"Error": {"Code": code, "Message": code}}, "GetItem")


@pytest.fixture()
def mock_table() -> MagicMock:
    return MagicMock()


@pytest.fixture()
def bookmark(mock_table: MagicMock) -> SyncBookmark:
    with patch("garmin_analytics_ingestion.bookmark.boto3") as mock_boto:
        mock_boto.resource.return_value.Table.return_value = mock_table
        bm = SyncBookmark("test-table", "eu-central-1")
        bm._table = mock_table  # type: ignore[assignment]
        return bm


class TestSyncBookmarkRead:
    def test_returns_epoch_when_no_item(self, bookmark: SyncBookmark, mock_table: MagicMock) -> None:
        mock_table.get_item.return_value = {"Item": None}
        result = bookmark.read()
        assert result == EPOCH

    def test_returns_epoch_when_item_has_no_timestamp(
        self, bookmark: SyncBookmark, mock_table: MagicMock
    ) -> None:
        mock_table.get_item.return_value = {"Item": {"pk": "BOOKMARK", "sk": "v1"}}
        result = bookmark.read()
        assert result == EPOCH

    def test_returns_parsed_timestamp(
        self, bookmark: SyncBookmark, mock_table: MagicMock
    ) -> None:
        ts = "2024-06-15T08:30:00+00:00"
        mock_table.get_item.return_value = {
            "Item": {
                "pk": "BOOKMARK",
                "sk": "v1",
                "last_activity_start_time_utc": ts,
            }
        }
        result = bookmark.read()
        expected = datetime(2024, 6, 15, 8, 30, 0, tzinfo=timezone.utc)
        assert result == expected

    def test_raises_on_invalid_iso_timestamp(
        self, bookmark: SyncBookmark, mock_table: MagicMock
    ) -> None:
        mock_table.get_item.return_value = {
            "Item": {
                "pk": "BOOKMARK",
                "sk": "v1",
                "last_activity_start_time_utc": "not-a-date",
            }
        }
        with pytest.raises(SyncBookmarkError, match="not valid ISO-8601"):
            bookmark.read()

    def test_raises_on_dynamodb_error(
        self, bookmark: SyncBookmark, mock_table: MagicMock
    ) -> None:
        mock_table.get_item.side_effect = _make_client_error("ProvisionedThroughputExceeded")
        with pytest.raises(SyncBookmarkError):
            bookmark.read()


class TestRecordRunOutcome:
    def test_also_records_the_latest_run_under_a_fixed_key(
        self, bookmark: SyncBookmark, mock_table: MagicMock
    ) -> None:
        bookmark.record_run_outcome(
            "run-9", success=False, activities_fetched=4, mode="backfill", failed=3
        )
        items = [c[1]["Item"] for c in mock_table.put_item.call_args_list]
        assert {i["pk"] for i in items} == {"RUN#run-9", "INGESTION"}
        latest = next(i for i in items if i["pk"] == "INGESTION")
        assert latest["sk"] == "last_run"
        assert latest["mode"] == "backfill"
        assert latest["failed"] == 3
        assert latest["success"] is False


class TestFailedRunRecord:
    def test_a_failed_run_stores_its_error_for_the_dashboard(
        self, bookmark: SyncBookmark, mock_table: MagicMock
    ) -> None:
        bookmark.record_run_outcome(
            "run-3", success=False, activities_fetched=0, mode="incremental",
            error_message="GarminAuthError: Token exchange failed with HTTP 500",
        )
        items = [c[1]["Item"] for c in mock_table.put_item.call_args_list]
        latest = next(i for i in items if i["pk"] == "INGESTION")
        assert latest["success"] is False
        assert latest["error_message"].startswith("GarminAuthError")


class TestRunLock:
    def test_acquires_when_free(self, bookmark: SyncBookmark, mock_table: MagicMock) -> None:
        assert bookmark.acquire_run_lock("run-1", ttl_seconds=960) is True
        kwargs = mock_table.put_item.call_args[1]
        assert kwargs["Item"]["run_id"] == "run-1"
        assert "attribute_not_exists(pk)" in kwargs["ConditionExpression"]

    def test_refuses_when_held(self, bookmark: SyncBookmark, mock_table: MagicMock) -> None:
        mock_table.put_item.side_effect = _make_client_error("ConditionalCheckFailedException")
        assert bookmark.acquire_run_lock("run-2", ttl_seconds=960) is False

    def test_release_only_deletes_own_lock(
        self, bookmark: SyncBookmark, mock_table: MagicMock
    ) -> None:
        bookmark.release_run_lock("run-1")
        kwargs = mock_table.delete_item.call_args[1]
        assert kwargs["ExpressionAttributeValues"] == {":run_id": "run-1"}

    def test_release_failure_is_not_fatal(
        self, bookmark: SyncBookmark, mock_table: MagicMock
    ) -> None:
        mock_table.delete_item.side_effect = _make_client_error("ConditionalCheckFailedException")
        bookmark.release_run_lock("run-1")  # Must not raise.


class TestSyncBookmarkWrite:
    def test_writes_item_to_dynamodb(
        self, bookmark: SyncBookmark, mock_table: MagicMock
    ) -> None:
        dt = datetime(2024, 7, 1, 10, 0, tzinfo=timezone.utc)
        bookmark.write(dt, run_id="run-123", mode="incremental")
        mock_table.put_item.assert_called_once()
        item = mock_table.put_item.call_args[1]["Item"]
        assert item["pk"] == "BOOKMARK"
        assert item["sk"] == "v1"
        assert item["last_run_id"] == "run-123"
        assert item["mode"] == "incremental"

    def test_raises_on_dynamodb_write_error(
        self, bookmark: SyncBookmark, mock_table: MagicMock
    ) -> None:
        mock_table.put_item.side_effect = _make_client_error("ConditionalCheckFailedException")
        with pytest.raises(SyncBookmarkError):
            bookmark.write(
                datetime(2024, 1, 1, tzinfo=timezone.utc),
                run_id="x",
                mode="incremental",
            )
