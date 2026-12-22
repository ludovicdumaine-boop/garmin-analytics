"""Embedded-metric-format log lines."""
from __future__ import annotations

import json

from garmin_analytics_common.metrics import NAMESPACE, metric_line


def test_metric_line_is_valid_emf() -> None:
    document = json.loads(metric_line("SyncCompleted", 1, "ingestion"))
    definition = document["_aws"]["CloudWatchMetrics"][0]
    assert definition["Namespace"] == NAMESPACE == "GarminAnalytics"
    assert definition["Dimensions"] == [["Service"]]
    assert definition["Metrics"] == [{"Name": "SyncCompleted", "Unit": "Count"}]
    assert document["Service"] == "ingestion" and document["SyncCompleted"] == 1
    assert isinstance(document["_aws"]["Timestamp"], int)
