"""One terrain run: find activities without terrain results, compute them, store them.

Work is discovered by comparing each activity's stream file (its S3 ETag) with
the ETag recorded in the summary when its terrain was computed. A reprocessed
activity therefore gets new terrain data automatically, and a change of the
method settings (config.method_id) recomputes everything.
"""

from __future__ import annotations

import math
import time
from collections.abc import Callable
from datetime import datetime, timezone
from typing import Any, Protocol

from garmin_analytics_common.logging import get_logger

from .config import TerrainConfig
from .elevation import gain_loss, smooth
from .models import StreamObject

logger = get_logger(__name__)

MIN_GPS_SAMPLES = 30  # Fewer positions than this: no meaningful elevation profile.
SAVE_EVERY = 25
MAX_PASSES = 3


class Store(Protocol):
    def list_streams(self) -> dict[int, StreamObject]: ...
    def read_stream(self, key: str) -> dict[str, list[Any]]: ...
    def write_terrain(self, stream_key: str, t_offsets: list[float | None],
                      heights: list[float | None]) -> None: ...
    def load_summary(self) -> dict[str, Any] | None: ...
    def save_summary(self, summary: dict[str, Any]) -> None: ...


class Heights(Protocol):
    def height(self, lat: float, lon: float) -> float | None: ...


def analyse(stream: dict[str, list[Any]], tiles: Heights, config: TerrainConfig) -> tuple[
    dict[str, Any], list[float | None]
]:
    """Terrain height for every stream row, and the statistics of this activity."""
    lats, lons, altitude = stream["lat"], stream["lon"], stream["altitude_m"]
    terrain: list[float | None] = [
        tiles.height(la, lo) if la is not None and lo is not None else None
        for la, lo in zip(lats, lons, strict=True)
    ]
    with_terrain = [h for h in terrain if h is not None]
    if len(with_terrain) < MIN_GPS_SAMPLES:
        return {"status": "no_gps", "samples": len(terrain), "gps_samples": len(with_terrain)}, terrain

    t_gain, t_loss = gain_loss(smooth(with_terrain, config.smooth_samples), config.min_climb_m)
    stats: dict[str, Any] = {
        "status": "ok", "samples": len(terrain), "gps_samples": len(with_terrain),
        "terrain_gain_m": round(t_gain, 1), "terrain_loss_m": round(t_loss, 1),
    }
    # Garmin's altitude over the same samples, counted with the same method.
    pairs = [(a, h) for a, h in zip(altitude, terrain, strict=True) if a is not None and h is not None]
    if len(pairs) >= MIN_GPS_SAMPLES:
        g_gain, g_loss = gain_loss(smooth([a for a, _ in pairs], config.smooth_samples),
                                   config.min_climb_m)
        offset = sum(a - h for a, h in pairs) / len(pairs)
        rms = math.sqrt(sum((a - h - offset) ** 2 for a, h in pairs) / len(pairs))
        stats.update({
            "garmin_stream_gain_m": round(g_gain, 1), "garmin_stream_loss_m": round(g_loss, 1),
            "offset_m": round(offset, 1), "rms_diff_m": round(rms, 1),
        })
    return stats, terrain


class Pipeline:
    def __init__(self, config: TerrainConfig, store: Store, tiles: Heights,
                 remaining_ms: Callable[[], int]) -> None:
        self._config = config
        self._store = store
        self._tiles = tiles
        self._remaining_ms = remaining_ms

    def run(self, mode: str) -> dict[str, Any]:
        started = time.monotonic()
        summary = self._store.load_summary()
        if mode == "recompute" or summary is None or summary.get("method") != self._config.method_id:
            logger.info("Starting from scratch", mode=mode, method=self._config.method_id)
            summary = {"version": 1, "method": self._config.method_id, "activities": {}}
        entries: dict[str, dict[str, Any]] = summary["activities"]

        done = failed = remaining = 0
        for pass_number in range(MAX_PASSES):
            streams = self._store.list_streams()
            for stale in set(entries) - {str(i) for i in streams}:
                del entries[stale]  # The activity no longer exists.
            todo = sorted(
                (i for i, s in streams.items() if self._needs_work(entries.get(str(i)), s,
                                                                   retry_errors=pass_number == 0)),
                reverse=True,  # Newest first.
            )
            if not todo:
                remaining = 0
                break
            processed = 0
            for activity_id in todo:
                if self._remaining_ms() < self._config.stop_when_remaining_ms:
                    break
                entry = self._process(streams[activity_id])
                entries[str(activity_id)] = entry
                processed += 1
                done += entry["status"] != "error"
                failed += entry["status"] == "error"
                if processed % SAVE_EVERY == 0:
                    self._store.save_summary(summary)
            remaining = len(todo) - processed
            if remaining:
                break
        self._store.save_summary(summary)

        outcome = {
            "mode": mode, "processed": done, "failed": failed, "remaining": remaining,
            "tiles_fetched": getattr(self._tiles, "fetched", 0),
            "duration_s": int(time.monotonic() - started),
        }
        logger.info("Terrain run finished", **outcome)
        return outcome

    @staticmethod
    def _needs_work(entry: dict[str, Any] | None, stream: StreamObject, retry_errors: bool) -> bool:
        if entry is None or entry.get("stream_etag") != stream.etag:
            return True
        return retry_errors and entry.get("status") == "error"

    def _process(self, stream: StreamObject) -> dict[str, Any]:
        base = {"stream_etag": stream.etag,
                "computed_at": datetime.now(timezone.utc).isoformat(timespec="seconds")}
        try:
            data = self._store.read_stream(stream.key)
            stats, terrain = analyse(data, self._tiles, self._config)
            if stats["status"] == "ok":
                self._store.write_terrain(stream.key, data["t_offset_s"], terrain)
            return {**base, **stats}
        except Exception as exc:  # noqa: BLE001 - one bad activity must not stop the run.
            logger.warning("Terrain failed for an activity", activity_id=stream.activity_id,
                           error=f"{type(exc).__name__}: {exc}"[:300])
            return {**base, "status": "error", "error": f"{type(exc).__name__}: {exc}"[:300]}
