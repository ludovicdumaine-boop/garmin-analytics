"""Lambda entry point for the terrain step.

Events:
- S3 'Object Created' for validated/_index.json (processing saved progress) -> "sync"
- the daily schedule (a safety net)                                         -> "sync"
- {"mode": "recompute"}   start over with every activity
- {"mode": "continue"}    self-invocation: the next chunk of a backlog
"""

from __future__ import annotations

import json
import os
import uuid
from typing import Any

import boto3
import structlog

from garmin_analytics_common.logging import configure_logging, get_logger

from .config import TerrainConfig
from .pipeline import Pipeline
from .state import TerrainState
from .store import TerrainStore
from .tiles import TileSource, s3_fetcher

configure_logging(os.environ.get("LOG_LEVEL", "INFO"))
logger = get_logger(__name__)

_tile_source: TileSource | None = None  # Kept between invocations of a warm Lambda.


def handler(event: dict[str, Any], context: Any) -> dict[str, Any]:
    global _tile_source  # noqa: PLW0603
    config = TerrainConfig.from_env()
    run_id = str(uuid.uuid4())
    mode = str(event["mode"]) if event.get("mode") in ("recompute", "continue") else "sync"
    structlog.contextvars.bind_contextvars(
        aws_request_id=getattr(context, "aws_request_id", "local"), run_id=run_id, mode=mode
    )
    state = TerrainState(config.sync_state_table, config.aws_region_name)
    if not state.acquire_lock(run_id):
        logger.warning("Another terrain run is in progress, skipping this one")
        return {"run_id": run_id, "skipped": "another run in progress"}

    try:
        if _tile_source is None or getattr(_tile_source, "zoom", config.zoom) != config.zoom:
            _tile_source = TileSource(s3_fetcher(), zoom=config.zoom)
        pipeline = Pipeline(
            config,
            TerrainStore(config.lake_bucket, config.aws_region_name),
            _tile_source,
            remaining_ms=context.get_remaining_time_in_millis,
        )
        outcome = pipeline.run(mode)
        state.record_outcome(outcome)
    finally:
        state.release_lock(run_id)

    if outcome["remaining"] > 0:
        boto3.client("lambda", region_name=config.aws_region_name).invoke(
            FunctionName=context.invoked_function_arn,
            InvocationType="Event",
            Payload=json.dumps({"mode": "continue"}).encode(),
        )
        logger.info("Continuation started", remaining=outcome["remaining"])
    return {"run_id": run_id, **outcome}
