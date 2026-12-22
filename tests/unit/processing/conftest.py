"""Fixtures: one real activity (approved for the repository) and Garmin's zone shape."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

FIXTURES = Path(__file__).parents[2] / "fixtures"

GARMIN_ZONES = [
    {"trainingMethod": "HR_MAX", "restingHeartRateUsed": None, "zone1Floor": 147,
     "zone2Floor": 161, "zone3Floor": 170, "zone4Floor": 176, "zone5Floor": 186,
     "maxHeartRateUsed": 193, "sport": "DEFAULT"},
    {"trainingMethod": "HR_MAX", "restingHeartRateUsed": None, "zone1Floor": 147,
     "zone2Floor": 161, "zone3Floor": 170, "zone4Floor": 176, "zone5Floor": 186,
     "maxHeartRateUsed": 193, "sport": "RUNNING"},
]


@pytest.fixture()
def activity_zip() -> bytes:
    return (FIXTURES / "sample_activity.zip").read_bytes()


@pytest.fixture()
def activity_metadata() -> dict[str, Any]:
    return json.loads((FIXTURES / "sample_metadata.json").read_text())
