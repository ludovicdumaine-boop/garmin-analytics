"""Prove the dashboard role works, and only does what it should.

Run through `scripts\\run_dashboard.cmd verify`. It reads every prepared table and
one activity stream (with timings), shows the sync status, and checks that the
role is refused things it must not do: listing the raw zone, writing to the lake,
and reading secrets. It never sends an event, so it cannot start a sync.
"""

from __future__ import annotations

import sys
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

import polars as pl
from botocore.exceptions import ClientError

from garmin_analytics_datalake.backend import connect

DENIED_CODES = {"AccessDenied", "AccessDeniedException", "403"}


def main() -> int:
    out_path = Path(sys.argv[1]) if len(sys.argv) > 1 else None
    lines: list[str] = []
    failures = 0

    def log(text: str) -> None:
        lines.append(text)
        print(text, flush=True)

    def timed(label: str, call: Callable[[], Any]) -> Any:
        started = time.perf_counter()
        result = call()
        rows = f", {result.height:,} rows" if hasattr(result, "height") else ""
        log(f"  {label}: {time.perf_counter() - started:.1f} s{rows}")
        return result

    def expect_denied(label: str, call: Callable[[], Any]) -> None:
        nonlocal failures
        try:
            call()
        except ClientError as exc:
            code = exc.response["Error"]["Code"]
            passed = code in DENIED_CODES
            failures += 0 if passed else 1
            log(f"  [{'PASS' if passed else 'FAIL'}] {label}: {code}")
        else:
            failures += 1
            log(f"  [FAIL] {label}: the call succeeded but should have been denied")

    log("== Identity")
    backend = connect()
    log(f"  {backend.identity_arn()}")

    log("== Reading the prepared tables")
    activities = timed("activities", backend.data.activities)
    timed("daily_metrics", backend.data.daily_metrics)
    timed("training_load", backend.data.training_load)
    timed("volume", backend.data.volume)

    log("== Reading one activity stream")
    recent = (
        activities.filter(pl.col("stream_status") == "ok")
        .sort("start_time", descending=True)
        .row(0, named=True)
    )
    stream = timed(
        f"stream of activity {recent['activity_id']}",
        lambda: backend.data.activity_stream(recent["activity_id"], recent["start_date_local"]),
    )
    if stream is None:
        failures += 1
        log("  [FAIL] no stream file found for the most recent activity")

    log("== Sync status")
    status = backend.state.sync_status()
    for name in ("bookmark", "ingestion", "processing"):
        log(f"  {name}: {status[name]}")
    log(f"  failed activities: {len(status['failed_activities'])}")

    log("== Things the role must NOT be able to do")
    s3 = backend.session.client("s3")
    bucket = backend.config.lake_bucket
    expect_denied("list the raw zone", lambda: s3.list_objects_v2(Bucket=bucket, Prefix="raw/"))
    expect_denied(
        "write into the lake",
        lambda: s3.put_object(Bucket=bucket, Key="lake/_access_test.txt", Body=b"x"),
    )
    expect_denied(
        "list secrets", lambda: backend.session.client("secretsmanager").list_secrets()
    )

    log(f"\n{'ALL CHECKS PASSED' if failures == 0 else f'{failures} CHECK(S) FAILED'}")
    if out_path:
        out_path.write_text("\n".join(lines), encoding="utf-8")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
