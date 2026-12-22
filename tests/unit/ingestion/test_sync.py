"""Unit tests for the sync orchestrator's backfill behaviour."""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from types import SimpleNamespace
from typing import Any

from garmin_analytics_common.exceptions import GarminApiError
from garmin_analytics_ingestion.bookmark import EPOCH
from garmin_analytics_ingestion.garmin_client import DAILY_RANGE_ENDPOINTS
from garmin_analytics_ingestion.sync import SyncOrchestrator, _window_starts


def _activity(activity_id: int, day: int) -> dict[str, Any]:
    return {
        "activityId": activity_id,
        "activityName": f"Run {activity_id}",
        "startTimeLocal": f"2024-01-{day:02d} 08:00:00",
    }


class FakeClient:
    def __init__(self, activities: list[dict[str, Any]], missing_files: set[int] = frozenset()):
        self.activities = activities
        self.missing_files = missing_files
        self.server_errors: set[int] = set()
        self.downloads: list[int] = []
        self.daily_calls: list[tuple[str, date, date]] = []

    def get_activities(self, start: int, limit: int) -> list[dict[str, Any]]:
        return self.activities[start : start + limit]

    def download_activity_file(self, activity_id: int) -> bytes:
        self.downloads.append(activity_id)
        if activity_id in self.missing_files:
            raise GarminApiError("not found", status_code=404)
        if activity_id in self.server_errors:
            raise GarminApiError("server error", status_code=500)
        return b"zip-bytes"

    def get_daily_range(self, metric: str, start: date, end: date) -> Any:
        self.daily_calls.append((metric, start, end))
        return {"metric": metric}

    def get_heart_rate_zones(self) -> Any:
        return [{"sport": "DEFAULT"}]


class FakeWriter:
    def __init__(self, oldest: date | None = None) -> None:
        self.keys: set[str] = set()
        self.json: dict[str, Any] = {}
        self.metadata_writes: list[int] = []
        self.oldest = oldest

    @staticmethod
    def _prefix(activity_id: int | str, d: date) -> str:
        return f"raw/garmin/activities/{d.year:04d}/{d.month:02d}/{activity_id}"

    def object_exists(self, key: str) -> bool:
        return key in self.keys

    def write_activity_metadata(self, activity_id: int, d: date, metadata: dict[str, Any]) -> str:
        key = f"{self._prefix(activity_id, d)}/metadata.json"
        self.keys.add(key)
        self.json[key] = metadata
        self.metadata_writes.append(int(activity_id))
        return key

    def read_json(self, key: str) -> Any | None:
        return self.json.get(key)

    def activities_without_file(self) -> list[tuple[int, date]]:
        out = []
        for key in self.keys:
            if not key.endswith("/metadata.json"):
                continue
            prefix = key.rsplit("/", 1)[0]
            if f"{prefix}/activity.zip" in self.keys or f"{prefix}/activity.nofile" in self.keys:
                continue
            parts = prefix.split("/")
            out.append((int(parts[-1]), date(int(parts[-3]), int(parts[-2]), 1)))
        return sorted(out)

    def write_activity_file(self, activity_id: int, d: date, fmt: str, data: bytes) -> str:
        key = f"{self._prefix(activity_id, d)}/activity.{fmt}"
        self.keys.add(key)
        return key

    @staticmethod
    def daily_range_key(metric: str, window_start: date) -> str:
        return f"raw/garmin/daily/{metric}/{window_start.isoformat()}.json"

    def write_daily_range(self, metric: str, window_start: date, end: date, data: Any) -> str:
        key = self.daily_range_key(metric, window_start)
        self.keys.add(key)
        return key

    def oldest_activity_date(self) -> date | None:
        return self.oldest

    def write_profile(self, name: str, data: Any) -> str:
        key = f"raw/garmin/profile/{name}.json"
        self.keys.add(key)
        return key

    def write_manifest(self, run_id: str, manifest: dict[str, Any]) -> str:
        return f"raw/manifest/{run_id}.json"


class FakeBookmark:
    def __init__(self, last: datetime = EPOCH) -> None:
        self.last = last
        self.state: dict[tuple[str, str], dict[str, Any]] = {}

    def read(self) -> datetime:
        return self.last

    def write(self, **kwargs: Any) -> None:
        pass

    def record_run_outcome(self, **kwargs: Any) -> None:
        pass

    def get_state(self, pk: str, sk: str) -> dict[str, Any] | None:
        return self.state.get((pk, sk))

    def put_state(self, pk: str, sk: str, **attributes: Any) -> None:
        self.state[(pk, sk)] = attributes

    def delete_state(self, pk: str, sk: str) -> None:
        self.state.pop((pk, sk), None)


def _orchestrator(
    client: FakeClient, writer: FakeWriter, cap: int, daily_cap: int = 1000,
    bookmark: FakeBookmark | None = None,
) -> SyncOrchestrator:
    config = SimpleNamespace(
        incremental_overlap_days=3,
        daily_metrics_overlap_days=0,
        max_activities_per_invocation=cap,
        max_daily_calls_per_invocation=daily_cap,
        metadata_recheck_days=30,
        retry_missing_every_days=7,
        retry_missing_max_attempts=3,
    )
    return SyncOrchestrator(config, client, writer, bookmark or FakeBookmark())  # type: ignore[arg-type]


def test_stored_activities_do_not_count_toward_cap() -> None:
    activities = [_activity(i, i) for i in range(1, 6)]
    writer = FakeWriter()
    for a in activities[:3]:  # The three newest are already stored.
        writer.write_activity_file(a["activityId"], date(2024, 1, a["activityId"]), "zip", b"")
    client = FakeClient(activities)

    result = _orchestrator(client, writer, cap=2).run(mode="backfill")

    assert client.downloads == [4, 5]
    assert result["activities_skipped_existing"] == 3
    assert result["activities_fetched"] == 2


def test_repeated_backfills_progress_and_complete() -> None:
    activities = [_activity(i, i) for i in range(1, 6)]
    client = FakeClient(activities)
    writer = FakeWriter()
    orchestrator = _orchestrator(client, writer, cap=2)

    first = orchestrator.run(mode="backfill")
    second = orchestrator.run(mode="backfill")
    third = orchestrator.run(mode="backfill")

    assert client.downloads == [1, 2, 3, 4, 5]
    assert not first["backfill_complete"]
    assert not second["backfill_complete"]
    assert third["backfill_complete"]


def test_daily_history_stores_final_windows_once() -> None:
    today = datetime.now(tz=timezone.utc).date()
    client = FakeClient([])
    writer = FakeWriter(oldest=today - timedelta(days=100))
    orchestrator = _orchestrator(client, writer, cap=10)
    windows = list(_window_starts(today - timedelta(days=100), today))
    metrics = len(DAILY_RANGE_ENDPOINTS)

    first = orchestrator.run(mode="backfill")
    calls_after_first = len(client.daily_calls)
    orchestrator.run(mode="backfill")

    assert first["daily_history_complete"]
    assert calls_after_first == len(windows) * metrics
    # Second run: only the window containing today is fetched again.
    assert len(client.daily_calls) - calls_after_first == metrics
    assert all(end <= today for _, _, end in client.daily_calls)


def test_daily_history_stops_at_call_limit() -> None:
    today = datetime.now(tz=timezone.utc).date()
    client = FakeClient([])
    writer = FakeWriter(oldest=today - timedelta(days=365))

    result = _orchestrator(client, writer, cap=10, daily_cap=5).run(mode="backfill")

    assert len(client.daily_calls) == 5
    assert not result["daily_history_complete"]
    assert not result["backfill_complete"]
    # Newest window first.
    assert client.daily_calls[0][1] == max(_window_starts(today, today))


def test_heart_rate_zones_are_stored_each_run() -> None:
    writer = FakeWriter()
    result = _orchestrator(FakeClient([]), writer, cap=10).run(mode="incremental")
    assert result["heart_rate_zones_stored"]
    assert "raw/garmin/profile/heart_rate_zones.json" in writer.keys


def test_uses_begin_timestamp_when_start_time_local_missing() -> None:
    # 2024-03-15T10:00:00Z in epoch milliseconds.
    activities = [{"activityId": 9, "beginTimestamp": 1710496800000}]
    client = FakeClient(activities)
    writer = FakeWriter()

    _orchestrator(client, writer, cap=10).run(mode="backfill")

    assert "raw/garmin/activities/2024/03/9/activity.zip" in writer.keys


def _recent(activity_id: int, days_ago: int, name: str) -> dict[str, Any]:
    day = datetime.now(tz=timezone.utc) - timedelta(days=days_ago)
    return {"activityId": activity_id, "activityName": name,
            "startTimeLocal": day.strftime("%Y-%m-%d %H:%M:%S"),
            "activityType": {"typeKey": "running"}, "distance": 10000.0}


class TestEditsInGarmin:
    def _stored(self, writer: FakeWriter, activity: dict[str, Any]) -> None:
        d = datetime.fromisoformat(activity["startTimeLocal"]).date()
        writer.write_activity_metadata(activity["activityId"], d, activity)
        writer.write_activity_file(activity["activityId"], d, "zip", b"")
        writer.metadata_writes.clear()

    def test_an_edited_summary_is_stored_again(self) -> None:
        writer = FakeWriter()
        self._stored(writer, _recent(1, 10, "Morning Run"))
        client = FakeClient([_recent(1, 10, "Hill repeats")])
        bookmark = FakeBookmark(last=datetime.now(tz=timezone.utc))
        result = _orchestrator(client, writer, cap=10, bookmark=bookmark).run(mode="incremental")
        assert result["activities_updated"] == ["1"]
        assert writer.metadata_writes == [1]
        assert client.downloads == []  # The file is not downloaded again.

    def test_an_unchanged_summary_is_left_alone(self) -> None:
        writer = FakeWriter()
        self._stored(writer, _recent(1, 10, "Morning Run"))
        client = FakeClient([_recent(1, 10, "Morning Run")])
        bookmark = FakeBookmark(last=datetime.now(tz=timezone.utc))
        result = _orchestrator(client, writer, cap=10, bookmark=bookmark).run(mode="incremental")
        assert result["activities_updated"] == []
        assert writer.metadata_writes == []

    def test_older_activities_are_not_compared(self) -> None:
        writer = FakeWriter()
        self._stored(writer, _recent(1, 45, "Morning Run"))
        client = FakeClient([_recent(1, 45, "Renamed")])
        bookmark = FakeBookmark(last=datetime.now(tz=timezone.utc))
        result = _orchestrator(client, writer, cap=10, bookmark=bookmark).run(mode="incremental")
        assert result["activities_updated"] == []


class TestFailedDownloadRetry:
    def _setup(self) -> tuple[FakeWriter, FakeBookmark]:
        writer = FakeWriter()
        writer.write_activity_metadata(7, date(2011, 5, 1), {"activityId": 7})  # No file stored.
        return writer, FakeBookmark(last=datetime.now(tz=timezone.utc))

    def test_a_failed_download_is_recovered(self) -> None:
        writer, bookmark = self._setup()
        client = FakeClient([])
        result = _orchestrator(client, writer, cap=10, bookmark=bookmark).run(mode="incremental")
        assert result["missing_files_retry"]["recovered"] == [7]
        assert "raw/garmin/activities/2011/05/7/activity.zip" in writer.keys
        # Not due again within the week.
        again = _orchestrator(client, writer, cap=10, bookmark=bookmark).run(mode="incremental")
        assert again["missing_files_retry"] == {"due": False}

    def test_gives_up_after_the_maximum_attempts(self) -> None:
        writer, bookmark = self._setup()
        client = FakeClient([])
        client.server_errors = {7}
        for attempt in range(1, 4):
            bookmark.state.pop(("DOWNLOAD_RETRY", "last_run"), None)  # Pretend a week passed.
            result = _orchestrator(client, writer, cap=10, bookmark=bookmark).run(mode="incremental")
            if attempt < 3:
                assert result["missing_files_retry"]["still_failing"] == [7]
                assert bookmark.state[("DOWNLOAD_RETRY", "7")]["attempts"] == attempt
        assert result["missing_files_retry"]["given_up"] == [7]
        assert "raw/garmin/activities/2011/05/7/activity.nofile" in writer.keys
        assert ("DOWNLOAD_RETRY", "7") not in bookmark.state
        assert result["failed_activity_ids"] == []  # A retry never fails the sync.


def test_missing_file_is_marked_and_not_requested_again() -> None:
    activities = [_activity(1, 1)]
    client = FakeClient(activities, missing_files={1})
    writer = FakeWriter()
    orchestrator = _orchestrator(client, writer, cap=10)

    orchestrator.run(mode="backfill")
    second = orchestrator.run(mode="backfill")

    assert client.downloads == [1]
    assert second["activities_skipped_existing"] == 1
    assert second["backfill_complete"]
