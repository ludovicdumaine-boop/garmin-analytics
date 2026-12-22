"""Lambda entry points: processing (`handler`) and weekly compaction (`compaction_handler`).

Processing events:
- S3 'Object Created' under raw/manifest/ (EventBridge)  -> mode "sync"
- {"mode": "recompute"} (dashboard setting change)       -> reprocess everything
- {"mode": "continue"}  (self-invocation)                -> next chunk of a backlog
"""

from __future__ import annotations

import json
import os
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any

import boto3
import structlog

from garmin_analytics_common.logging import configure_logging, get_logger

from .config import ProcessingConfig
from .lake import Lake
from .pipeline import Pipeline
from .raw_store import RawStore
from .schemas import TABLES
from .settings import ProcessingSettings, SettingsStore
from .state import ProcessingState

configure_logging(os.environ.get("LOG_LEVEL", "INFO"))
logger = get_logger(__name__)
_config = ProcessingConfig()  # type: ignore[call-arg]

KMS_KEY_ALIAS = "alias/garmin-analytics-data"
COMPACT_ABOVE_FILES = 32
SNAPSHOT_RETENTION_DAYS = 7


def _mode(event: dict[str, Any]) -> str:
    if event.get("mode") in ("recompute", "continue"):
        return str(event["mode"])
    return "sync"


def handler(event: dict[str, Any], context: Any) -> dict[str, Any]:
    run_id = str(uuid.uuid4())
    mode = _mode(event)
    structlog.contextvars.bind_contextvars(
        aws_request_id=getattr(context, "aws_request_id", "local"), run_id=run_id, mode=mode
    )
    state = ProcessingState(_config.sync_state_table, _config.aws_region_name)
    if not state.acquire_lock(run_id):
        logger.warning("Another processing run is in progress, skipping this one")
        return {"run_id": run_id, "skipped": "another run in progress"}

    try:
        settings, overrides = ProcessingSettings(), {}
        if _config.settings_table and _config.overrides_table:
            store = SettingsStore(_config.settings_table, _config.overrides_table,
                                  _config.aws_region_name)
            settings, overrides = store.settings(), store.sport_overrides()
        logger.info("Settings loaded", zone_mode=settings.zone_mode,
                    custom_floors=settings.custom_floors, custom_sports=settings.custom_sports,
                    sport_corrections=len(overrides))
        pipeline = Pipeline(
            _config,
            RawStore(_config.lake_bucket, _config.aws_region_name, KMS_KEY_ALIAS),
            Lake.glue(_config.lake_bucket, _config.glue_database, _config.aws_region_name),
            state,
            remaining_ms=context.get_remaining_time_in_millis,
            settings=settings,
            sport_overrides=overrides,
        )
        outcome = pipeline.run(mode)
    finally:
        state.release_lock(run_id)

    if outcome["remaining"] > 0:
        # Release first (above), so the continuation can take the lock.
        boto3.client("lambda", region_name=_config.aws_region_name).invoke(
            FunctionName=context.invoked_function_arn,
            InvocationType="Event",
            Payload=json.dumps({"mode": "continue"}).encode(),
        )
        logger.info("Continuation started", remaining=outcome["remaining"])
    return {"run_id": run_id, **outcome}


def compaction_handler(event: dict[str, Any], context: Any) -> dict[str, Any]:
    """Weekly: rewrite fragmented tables and expire old snapshots.

    Compaction rewrites a table (read, then overwrite) when it has more than
    COMPACT_ABOVE_FILES data files; at this data size that is cheap. Snapshot
    expiry uses pyiceberg's maintenance API when the installed version has it.
    """
    lake = Lake.glue(_config.lake_bucket, _config.glue_database, _config.aws_region_name)
    cutoff = datetime.now(timezone.utc) - timedelta(days=SNAPSHOT_RETENTION_DAYS)
    report: dict[str, Any] = {}
    for name in TABLES:
        tbl = lake.table(name)
        files = tbl.inspect.files().num_rows
        rewritten = False
        if files > COMPACT_ABOVE_FILES:
            tbl.overwrite(tbl.scan().to_arrow())
            rewritten = True
        expired = _expire_snapshots(tbl, cutoff)
        report[name] = {"files_before": files, "rewritten": rewritten, "snapshots_expired": expired}
        logger.info("Table maintained", table=name, **report[name])

    ProcessingState(_config.sync_state_table, _config.aws_region_name).record_outcome(
        {"mode": "compaction", "tables": len(report), "report": json.dumps(report)},
        pk="COMPACTION",  # Its own record: it must not overwrite the last processing run.
    )
    return report


def _expire_snapshots(tbl: Any, cutoff: datetime) -> bool:
    maintenance = getattr(tbl, "maintenance", None)
    expire = getattr(maintenance, "expire_snapshots", None)
    if expire is None:
        logger.warning("Snapshot expiry not available in this pyiceberg version")
        return False
    try:
        expire().older_than(cutoff).commit()
    except (AttributeError, TypeError) as exc:
        logger.warning("Snapshot expiry call failed", error=str(exc))
        return False
    return True
