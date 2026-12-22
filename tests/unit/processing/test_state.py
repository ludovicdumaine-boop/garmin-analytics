"""Processing state: compaction must not overwrite the last processing run."""
from __future__ import annotations

from unittest.mock import MagicMock, patch

import pytest

pytest.importorskip("boto3")

from garmin_analytics_processing.state import ProcessingState  # noqa: E402


@pytest.fixture()
def state_and_table() -> tuple[ProcessingState, MagicMock]:
    table = MagicMock()
    with patch("garmin_analytics_processing.state.boto3") as boto:
        boto.resource.return_value.Table.return_value = table
        return ProcessingState("sync-state", "eu-central-1"), table


def test_processing_outcome_is_recorded_under_processing(
    state_and_table: tuple[ProcessingState, MagicMock],
) -> None:
    state, table = state_and_table
    state.record_outcome({"mode": "sync", "processed": 5})
    item = table.put_item.call_args[1]["Item"]
    assert (item["pk"], item["sk"]) == ("PROCESSING", "last_run")
    assert item["processed"] == 5


def test_compaction_outcome_has_its_own_key(
    state_and_table: tuple[ProcessingState, MagicMock],
) -> None:
    state, table = state_and_table
    state.record_outcome({"mode": "compaction", "tables": 6}, pk="COMPACTION")
    item = table.put_item.call_args[1]["Item"]
    assert (item["pk"], item["sk"]) == ("COMPACTION", "last_run")
