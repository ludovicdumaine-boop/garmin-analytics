"""User settings and sport corrections, written by the dashboard, read at the start of a run.

Settings: table `garmin-analytics-settings`, item pk "settings", sk "v1".
Sport corrections: table `garmin-analytics-pr-overrides`, pk "OVERRIDES", sk = activity id.
A missing item or attribute means "as before": Garmin's zones and the default thresholds.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any

from garmin_analytics_analytics.intensity import IntensityThresholds

ZONE_MODES = ("garmin", "custom")
CUSTOM_SPORTS = ("foot", "all")  # "foot": running and hiking; "all": every sport.
FOOT_SPORTS = frozenset({"running", "hiking"})

SETTINGS_KEY = {"pk": "settings", "sk": "v1"}
OVERRIDES_PK = "OVERRIDES"


def _number(value: Any) -> float | None:
    if value is None or value == "":
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


@dataclass(frozen=True)
class ProcessingSettings:
    zone_mode: str = "garmin"
    custom_floors: tuple[int, int, int, int, int] | None = None
    custom_sports: str = "foot"
    hr_max: float | None = None
    hr_rest: float | None = None
    thresholds: IntensityThresholds = field(default_factory=IntensityThresholds)

    def custom_zones_apply(self, sport_group: str) -> bool:
        if self.zone_mode != "custom" or self.custom_floors is None:
            return False
        return self.custom_sports == "all" or sport_group in FOOT_SPORTS

    @classmethod
    def from_item(cls, item: Mapping[str, Any] | None) -> ProcessingSettings:
        """Read the stored item, ignoring anything invalid (the defaults then apply)."""
        if not item:
            return cls()
        floors_raw = item.get("custom_floors")
        floors: tuple[int, ...] | None = None
        if isinstance(floors_raw, (list, tuple)) and len(floors_raw) == 5:
            numbers = [_number(v) for v in floors_raw]
            if all(n is not None for n in numbers):
                candidate = tuple(int(n) for n in numbers)  # type: ignore[arg-type]
                if all(b > a for a, b in zip(candidate, candidate[1:], strict=False)):
                    floors = candidate
        mode = item.get("zone_mode") if item.get("zone_mode") in ZONE_MODES else "garmin"
        sports = item.get("custom_sports") if item.get("custom_sports") in CUSTOM_SPORTS else "foot"
        defaults = IntensityThresholds()
        hard_share = _number(item.get("hard_share_z45"))
        hard_min = _number(item.get("hard_min_z5_s"))
        easy_share = _number(item.get("easy_share_below_z3"))
        return cls(
            zone_mode=mode,  # type: ignore[arg-type]
            custom_floors=floors,  # type: ignore[arg-type]
            custom_sports=sports,  # type: ignore[arg-type]
            hr_max=_number(item.get("hr_max")),
            hr_rest=_number(item.get("hr_rest")),
            thresholds=IntensityThresholds(
                hard_share_z45=hard_share if hard_share is not None else defaults.hard_share_z45,
                hard_min_z5_s=hard_min if hard_min is not None else defaults.hard_min_z5_s,
                easy_share_below_z3=easy_share if easy_share is not None else defaults.easy_share_below_z3,
            ),
        )


def sport_overrides(items: list[Mapping[str, Any]]) -> dict[int, str]:
    """Activity id -> corrected sport group, from the override items."""
    out: dict[int, str] = {}
    for item in items:
        sport = item.get("sport_group")
        try:
            activity_id = int(item["sk"])
        except (KeyError, TypeError, ValueError):
            continue
        if sport:
            out[activity_id] = str(sport)
    return out


class SettingsStore:
    """Reads both tables with boto3 (imported lazily so the module stays testable)."""

    def __init__(self, settings_table: str, overrides_table: str, region: str) -> None:
        import boto3

        dynamodb = boto3.resource("dynamodb", region_name=region)
        self._settings = dynamodb.Table(settings_table)
        self._overrides = dynamodb.Table(overrides_table)

    def settings(self) -> ProcessingSettings:
        item = self._settings.get_item(Key=SETTINGS_KEY).get("Item")
        return ProcessingSettings.from_item(_plain(item) if item else None)

    def sport_overrides(self) -> dict[int, str]:
        from boto3.dynamodb.conditions import Key

        items: list[Mapping[str, Any]] = []
        kwargs: dict[str, Any] = {"KeyConditionExpression": Key("pk").eq(OVERRIDES_PK)}
        while True:
            page = self._overrides.query(**kwargs)
            items += page.get("Items", [])
            if "LastEvaluatedKey" not in page:
                return sport_overrides(items)
            kwargs["ExclusiveStartKey"] = page["LastEvaluatedKey"]


def _plain(value: Any) -> Any:
    if isinstance(value, Decimal):
        return float(value)
    if isinstance(value, dict):
        return {k: _plain(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_plain(v) for v in value]
    return value
