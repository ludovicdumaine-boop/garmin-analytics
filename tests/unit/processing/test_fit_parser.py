"""FIT parsing on the real sample activity, plus record conversion rules."""
from __future__ import annotations

import io
import zipfile
from datetime import datetime, timezone

import pytest

from garmin_analytics_processing.fit_parser import (
    SEMICIRCLES_TO_DEGREES,
    UnsupportedFormatError,
    parse_original,
    record_to_sample,
)


def test_parses_real_activity(activity_zip: bytes) -> None:
    parsed = parse_original(activity_zip)
    assert parsed.sport == "running"
    # Smart recording: 684 samples over a 53-minute run.
    assert len(parsed.samples) == 684
    first = parsed.samples[0]
    assert first["timestamp"] == datetime(2026, 3, 20, 16, 20, 36, tzinfo=timezone.utc)
    assert first["lat"] == pytest.approx(47.5991, abs=1e-3)
    assert first["hr"] == 73.0
    assert all(s["distance_m"] is not None for s in parsed.samples)


def test_record_prefers_enhanced_fields_and_converts_semicircles() -> None:
    sample = record_to_sample({
        "timestamp": datetime(2026, 1, 1, tzinfo=timezone.utc),
        "position_lat": 2**30, "position_long": -(2**30),
        "speed": 1.0, "enhanced_speed": 2.5, "altitude": 10.0, "enhanced_altitude": 12.0,
        "heart_rate": 140,
    })
    assert sample is not None
    assert sample["lat"] == pytest.approx(2**30 * SEMICIRCLES_TO_DEGREES)  # 90 degrees
    assert sample["lon"] == pytest.approx(-90.0)
    assert sample["speed_mps"] == 2.5
    assert sample["altitude_m"] == 12.0


def test_record_without_timestamp_is_skipped() -> None:
    assert record_to_sample({"heart_rate": 140}) is None


def test_non_fit_original_is_unsupported() -> None:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as zf:
        zf.writestr("123.tcx", "<TrainingCenterDatabase/>")
    with pytest.raises(UnsupportedFormatError):
        parse_original(buffer.getvalue())
