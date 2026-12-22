"""The terrain run: discovery, analysis, summary, restarts."""
from __future__ import annotations

from typing import Any

import pytest

from garmin_analytics_terrain.config import TerrainConfig
from garmin_analytics_terrain.pipeline import Pipeline, analyse
from garmin_analytics_terrain.models import StreamObject

CONFIG = TerrainConfig(lake_bucket="b", sync_state_table="t")


class FakeTiles:
    """Terrain rises one metre per 0.001 degrees of longitude."""

    fetched = 0

    def height(self, lat: float, lon: float) -> float | None:
        return lon * 1000


def stream(samples: int = 200, gps: bool = True, spike: bool = False) -> dict[str, list[Any]]:
    lons = [i * 0.001 for i in range(samples)]
    altitude = [1000 * lon + 50 for lon in lons]  # The same shape, 50 m higher.
    if spike:
        altitude[100] += 400
    return {
        "t_offset_s": [float(i) for i in range(samples)],
        "lat": [48.0] * samples if gps else [None] * samples,
        "lon": lons if gps else [None] * samples,
        "altitude_m": altitude,
    }


class FakeStore:
    def __init__(self) -> None:
        self.objects: dict[int, tuple[str, dict[str, list[Any]]]] = {}
        self.written: dict[str, list[Any]] = {}
        self.summary: dict[str, Any] | None = None
        self.reads = 0

    def put(self, activity_id: int, etag: str, data: dict[str, list[Any]]) -> None:
        self.objects[activity_id] = (etag, data)

    def list_streams(self) -> dict[int, StreamObject]:
        return {i: StreamObject(i, f"validated/activities/2026/01/{i}/streams.parquet", etag)
                for i, (etag, _) in self.objects.items()}

    def read_stream(self, key: str) -> dict[str, list[Any]]:
        self.reads += 1
        activity_id = int(key.split("/")[-2])
        data = self.objects[activity_id][1]
        if data is None:
            raise RuntimeError("broken file")
        return data

    def write_terrain(self, stream_key: str, t_offsets: list[Any], heights: list[Any]) -> None:
        self.written[stream_key] = heights

    def load_summary(self) -> dict[str, Any] | None:
        return self.summary

    def save_summary(self, summary: dict[str, Any]) -> None:
        self.summary = summary


def run(store: FakeStore, mode: str = "sync", remaining_ms: int = 900_000,
        config: TerrainConfig = CONFIG) -> dict[str, Any]:
    return Pipeline(config, store, FakeTiles(), lambda: remaining_ms).run(mode)


class TestAnalyse:
    def test_gain_and_the_comparison_with_garmin(self) -> None:
        stats, terrain = analyse(stream(), FakeTiles(), CONFIG)
        assert stats["status"] == "ok"
        assert 190 <= stats["terrain_gain_m"] <= 200
        assert stats["terrain_loss_m"] == 0
        assert stats["offset_m"] == pytest.approx(50.0, abs=0.1)
        assert stats["rms_diff_m"] == pytest.approx(0.0, abs=0.1)
        assert len(terrain) == 200

    def test_a_spike_inflates_garmin_but_not_terrain(self) -> None:
        stats, _ = analyse(stream(spike=True), FakeTiles(), CONFIG)
        # Smoothing over 5 samples spreads a 400 m spike to about 80 m, so it still adds about that.
        assert stats["garmin_stream_gain_m"] > stats["terrain_gain_m"] + 50
        assert stats["garmin_stream_loss_m"] > 50

    def test_no_gps(self) -> None:
        stats, terrain = analyse(stream(gps=False), FakeTiles(), CONFIG)
        assert stats["status"] == "no_gps"
        assert all(h is None for h in terrain)

    def test_missing_garmin_altitude_still_gives_terrain(self) -> None:
        data = stream()
        data["altitude_m"] = [None] * 200
        stats, _ = analyse(data, FakeTiles(), CONFIG)
        assert stats["status"] == "ok"
        assert "garmin_stream_gain_m" not in stats


class TestRun:
    def test_new_activities_are_processed_and_written(self) -> None:
        store = FakeStore()
        store.put(1, "a", stream())
        store.put(2, "b", stream(gps=False))
        outcome = run(store)
        assert outcome["processed"] == 2 and outcome["remaining"] == 0
        assert store.summary["method"] == CONFIG.method_id
        assert store.summary["activities"]["1"]["status"] == "ok"
        assert store.summary["activities"]["2"]["status"] == "no_gps"
        assert list(store.written) == ["validated/activities/2026/01/1/streams.parquet"]

    def test_nothing_is_redone_when_nothing_changed(self) -> None:
        store = FakeStore()
        store.put(1, "a", stream())
        run(store)
        reads = store.reads
        assert run(store)["processed"] == 0
        assert store.reads == reads

    def test_a_changed_stream_is_recomputed(self) -> None:
        store = FakeStore()
        store.put(1, "a", stream())
        run(store)
        store.put(1, "a2", stream())
        assert run(store)["processed"] == 1

    def test_changed_settings_recompute_everything(self) -> None:
        store = FakeStore()
        store.put(1, "a", stream())
        run(store)
        other = TerrainConfig(lake_bucket="b", sync_state_table="t", min_climb_m=5.0)
        assert run(store, config=other)["processed"] == 1
        assert store.summary["method"] == other.method_id

    def test_recompute_mode_redoes_everything(self) -> None:
        store = FakeStore()
        store.put(1, "a", stream())
        run(store)
        assert run(store, mode="recompute")["processed"] == 1

    def test_one_broken_activity_does_not_stop_the_run(self) -> None:
        store = FakeStore()
        store.put(1, "a", stream())
        store.put(2, "b", None)  # type: ignore[arg-type]
        outcome = run(store)
        assert outcome["processed"] == 1 and outcome["failed"] == 1
        assert store.summary["activities"]["2"]["status"] == "error"

    def test_errors_are_retried_on_the_next_run(self) -> None:
        store = FakeStore()
        store.put(2, "b", None)  # type: ignore[arg-type]
        run(store)
        store.objects[2] = ("b", stream())
        assert run(store)["processed"] == 1
        assert store.summary["activities"]["2"]["status"] == "ok"

    def test_stops_when_time_runs_out_and_reports_what_remains(self) -> None:
        store = FakeStore()
        for i in range(1, 4):
            store.put(i, "a", stream())
        outcome = run(store, remaining_ms=1000)
        assert outcome["processed"] == 0 and outcome["remaining"] == 3

    def test_deleted_activities_leave_the_summary(self) -> None:
        store = FakeStore()
        store.put(1, "a", stream())
        store.put(2, "a", stream())
        run(store)
        del store.objects[2]
        run(store)
        assert set(store.summary["activities"]) == {"1"}
