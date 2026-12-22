"""CloudWatch metrics written as log lines (embedded metric format).

Lambda forwards stdout to CloudWatch Logs, which turns a line in this format
into a metric. No AWS call and no extra IAM permission are needed.
Format: https://docs.aws.amazon.com/AmazonCloudWatch/latest/monitoring/CloudWatch_Embedded_Metric_Format_Specification.html
"""

from __future__ import annotations

import json
import sys
import time
from typing import Any

NAMESPACE = "GarminAnalytics"


def metric_line(name: str, value: float, service: str, unit: str = "Count") -> str:
    document: dict[str, Any] = {
        "_aws": {
            "Timestamp": int(time.time() * 1000),
            "CloudWatchMetrics": [{
                "Namespace": NAMESPACE,
                "Dimensions": [["Service"]],
                "Metrics": [{"Name": name, "Unit": unit}],
            }],
        },
        "Service": service,
        name: value,
    }
    return json.dumps(document)


def emit_metric(name: str, value: float, service: str, unit: str = "Count") -> None:
    """Write one metric value (dimension Service=<service>) to the Lambda log."""
    sys.stdout.write(metric_line(name, value, service, unit) + "\n")
    sys.stdout.flush()
