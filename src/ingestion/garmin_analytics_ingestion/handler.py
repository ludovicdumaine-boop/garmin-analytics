"""Lambda entry point for the ingestion function.

The handler is invoked by:
- EventBridge Scheduler (daily incremental sync).
- EventBridge rule on "SyncRequested" events from the UI.
- Self-reinvocation for backfill chunking.

Expected event structure::

    {
        "mode": "incremental" | "backfill",
        "run_id": "<uuid>"   # optional; generated if absent
    }

Authentication flow:
  1. Retrieve personal API key from Secrets Manager (GarminLD secret).
  2. Retrieve cached bearer token from garmin-analytics/garmin-bearer-token.
  3. If token is still valid (>1h remaining), reuse it.
  4. Otherwise exchange the API key for a fresh 24-hour JWT.
  5. Persist the fresh token back to the cache secret.
"""

from __future__ import annotations

import os
import uuid
from datetime import datetime, timezone
from typing import Any

import structlog

from garmin_analytics_common.logging import configure_logging, get_logger
from garmin_analytics_common.metrics import emit_metric

from .bookmark import LOCK_TTL_SECONDS, SyncBookmark
from .config import IngestionConfig
from .garmin_client import GarminClient
from .s3_writer import S3RawWriter
from .secrets import get_api_key, get_cached_bearer_token, put_bearer_token
from .sync import SyncOrchestrator

configure_logging(os.environ.get("LOG_LEVEL", "INFO"))
logger = get_logger(__name__)

_config = IngestionConfig()  # type: ignore[call-arg]


def handler(event: dict[str, Any], context: Any) -> dict[str, Any]:
    """Lambda handler for the ingestion function.

    Args:
        event:   EventBridge or scheduler payload.
        context: Lambda context object.

    Returns:
        Summary dict from SyncOrchestrator.run().
    """
    run_id: str = event.get("run_id") or str(uuid.uuid4())
    mode: str = event.get("mode", "incremental")

    structlog.contextvars.bind_contextvars(
        aws_request_id=getattr(context, "aws_request_id", "local"),
        function_name=getattr(context, "function_name", "local"),
        run_id=run_id,
        mode=mode,
    )

    logger.info("Ingestion Lambda invoked")

    # ── Run lock: one run at a time, taken before any Garmin call ────────────
    bookmark = SyncBookmark(
        table_name=_config.sync_state_table,
        region=_config.aws_region_name,
    )
    if not bookmark.acquire_run_lock(run_id, LOCK_TTL_SECONDS):
        logger.warning("Another ingestion run is in progress, skipping this one")
        return {"run_id": run_id, "mode": mode, "skipped": "another run in progress"}

    try:
        result = _run(run_id, mode, bookmark)
        # Alerts: "no successful sync for N days" watches this metric.
        emit_metric("SyncCompleted", 1, service="ingestion")
        _emit_compaction_age(bookmark)
        return result
    except Exception as exc:
        # Make the failure visible on the dashboard, then let Lambda see it too.
        bookmark.record_run_outcome(
            run_id=run_id,
            success=False,
            activities_fetched=0,
            error_message=f"{type(exc).__name__}: {exc}",
            mode=mode,
        )
        raise
    finally:
        bookmark.release_run_lock(run_id)


def _emit_compaction_age(bookmark: SyncBookmark) -> None:
    """Days since the last weekly compaction, for the "compaction stale" alarm (FR-3.3.2).

    Written by the daily sync because a missing compaction cannot report itself.
    """
    try:
        item = bookmark.get_state("COMPACTION", "last_run")
        if not item or not item.get("recorded_at"):
            return
        recorded = datetime.fromisoformat(str(item["recorded_at"]))
        age = (datetime.now(tz=timezone.utc) - recorded).total_seconds() / 86400
        emit_metric("DaysSinceCompaction", round(age, 2), service="compaction", unit="None")
    except Exception as exc:  # noqa: BLE001 - monitoring must never fail a sync.
        logger.warning("Could not report the compaction age", error=str(exc))


def _run(run_id: str, mode: str, bookmark: SyncBookmark) -> dict[str, Any]:
    """Authenticate, then run the sync. Called only while holding the run lock."""
    # ── Retrieve API key ─────────────────────────────────────────────────────
    api_key = get_api_key(_config.garmin_api_key_secret_arn, _config.aws_region_name)

    # ── Retrieve (or exchange for) bearer token ───────────────────────────────
    cached = get_cached_bearer_token(
        _config.garmin_bearer_token_secret_arn, _config.aws_region_name
    )
    cached_token: str | None = cached.get("token")
    cached_expires_at: str | None = cached.get("expires_at")

    client, fresh_token, fresh_expires_at = GarminClient.from_api_key(
        api_key,
        cached_token=cached_token,
        cached_expires_at=cached_expires_at,
    )

    # Persist the token if it changed (new exchange or first run).
    if fresh_token != cached_token:
        put_bearer_token(
            _config.garmin_bearer_token_secret_arn,
            fresh_token,
            fresh_expires_at,
            _config.aws_region_name,
        )

    # ── Initialise pipeline components ───────────────────────────────────────
    writer = S3RawWriter(
        bucket=_config.lake_bucket,
        kms_key_id="alias/garmin-analytics-data",
        region=_config.aws_region_name,
    )
    orchestrator = SyncOrchestrator(_config, client, writer, bookmark)

    # ── Run ───────────────────────────────────────────────────────────────────
    return orchestrator.run(mode=mode, run_id=run_id)
