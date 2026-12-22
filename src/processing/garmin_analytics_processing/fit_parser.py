"""Read the original activity file (a ZIP from Garmin) and parse FIT records."""

from __future__ import annotations

import io
import zipfile
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

import fitdecode

SEMICIRCLES_TO_DEGREES = 180.0 / 2**31


class UnsupportedFormatError(Exception):
    """The original file is not a FIT file (for example an old TCX or GPX upload)."""


@dataclass
class ParsedFit:
    sport: str | None = None
    sub_sport: str | None = None
    samples: list[dict[str, Any]] = field(default_factory=list)


def original_file(zip_bytes: bytes) -> tuple[str, bytes]:
    """Return (name, bytes) of the first file in Garmin's activity ZIP."""
    with zipfile.ZipFile(io.BytesIO(zip_bytes)) as zf:
        names = [n for n in zf.namelist() if not n.endswith("/")]
        if not names:
            raise UnsupportedFormatError("empty ZIP")
        fit = [n for n in names if n.lower().endswith(".fit")]
        name = fit[0] if fit else names[0]
        return name, zf.read(name)


def _degrees(semicircles: Any) -> float | None:
    if semicircles is None:
        return None
    try:
        return float(semicircles) * SEMICIRCLES_TO_DEGREES
    except (TypeError, ValueError):
        return None


def _number(value: Any) -> float | None:
    if value is None:
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def record_to_sample(values: dict[str, Any]) -> dict[str, Any] | None:
    """Convert one FIT 'record' message to a sample; None if it has no timestamp."""
    timestamp = values.get("timestamp")
    if not isinstance(timestamp, datetime):
        return None
    speed = values.get("enhanced_speed")
    if speed is None:
        speed = values.get("speed")
    altitude = values.get("enhanced_altitude")
    if altitude is None:
        altitude = values.get("altitude")
    return {
        "timestamp": timestamp,
        "lat": _degrees(values.get("position_lat")),
        "lon": _degrees(values.get("position_long")),
        "hr": _number(values.get("heart_rate")),
        "speed_mps": _number(speed),
        "altitude_m": _number(altitude),
        "distance_m": _number(values.get("distance")),
        "cadence": _number(values.get("cadence")),
        "power_w": _number(values.get("power")),
        "temperature_c": _number(values.get("temperature")),
    }


def parse_fit(data: bytes) -> ParsedFit:
    """Parse FIT bytes into samples (one per 'record' message) and the sport."""
    parsed = ParsedFit()
    with fitdecode.FitReader(io.BytesIO(data)) as reader:
        for frame in reader:
            if not isinstance(frame, fitdecode.FitDataMessage):
                continue
            if frame.name == "record":
                sample = record_to_sample({f.name: f.value for f in frame.fields})
                if sample is not None:
                    parsed.samples.append(sample)
            elif frame.name in ("session", "sport") and parsed.sport is None:
                values = {f.name: f.value for f in frame.fields}
                parsed.sport = _text(values.get("sport"))
                parsed.sub_sport = _text(values.get("sub_sport"))
    return parsed


def _text(value: Any) -> str | None:
    return None if value is None else str(value)


def parse_original(zip_bytes: bytes) -> ParsedFit:
    """Unzip Garmin's original file and parse it. Raises UnsupportedFormatError for non-FIT."""
    name, data = original_file(zip_bytes)
    if not name.lower().endswith(".fit"):
        raise UnsupportedFormatError(f"original file is {name.rsplit('.', 1)[-1].upper()}")
    return parse_fit(data)
