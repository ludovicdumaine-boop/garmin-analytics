"""Sanity-check the curated tables through Athena, and show the last processing run.

Usage: python scripts/verify_lake.py [output_file]
Needs AWS credentials with Athena, Glue, S3 and KMS access (your normal profile).
Query results are written to the artifacts bucket (not the data lake).
"""

from __future__ import annotations

import sys
import time
from pathlib import Path
from typing import Any

import boto3

REGION = "eu-central-1"
DATABASE = "garmin_analytics"
STATE_TABLE = "garmin-analytics-sync-state"

QUERIES: list[tuple[str, str]] = [
    ("activities: totals and duplicates",
     "SELECT count(*) n, count_if(deleted) deleted, count(*) - count(distinct activity_id) dupes, "
     "min(start_date_local) first_day, max(start_date_local) last_day FROM activities"),
    ("activities dated before 2008 (suspect dates)",
     "SELECT activity_id, sport_type, start_time, start_date_local, round(distance_m) dist_m, "
     "round(duration_s) dur_s, name FROM activities "
     "WHERE start_date_local < DATE '2008-01-01' ORDER BY start_time LIMIT 20"),
    ("TRIMP coverage by year",
     "SELECT year(a.start_date_local) yr, count(*) activities, count(m.trimp) with_trimp "
     "FROM activities a JOIN activity_metrics m ON a.activity_id = m.activity_id "
     "GROUP BY 1 ORDER BY 1"),
    ("implausible best efforts (1 km in under 120 s)",
     "SELECT count(*) n FROM activity_metrics WHERE best_time_1000m < 120"),
    ("activities by sport and stream status",
     "SELECT sport_group, stream_status, count(*) n FROM activities GROUP BY 1, 2 ORDER BY 1, 2"),
    ("activities without a metrics row (expect 0)",
     "SELECT count(*) n FROM activities a LEFT JOIN activity_metrics m "
     "ON a.activity_id = m.activity_id WHERE m.activity_id IS NULL"),
    ("TRIMP method x intensity",
     "SELECT trimp_method, intensity_class, count(*) n, round(avg(trimp), 1) avg_trimp "
     "FROM activity_metrics GROUP BY 1, 2 ORDER BY 1, 2"),
    ("zone source x resting-HR source",
     "SELECT zone_source, hr_rest_source, count(*) n FROM activity_metrics "
     "GROUP BY 1, 2 ORDER BY 3 DESC"),
    ("fastest running efforts (look for activities mis-tagged as running)",
     "SELECT a.activity_id, a.sport_type, a.start_date_local, a.name, round(a.distance_m) dist_m, "
     "round(a.duration_s) dur_s, round(a.avg_speed_mps, 1) avg_mps, round(m.best_time_1000m) b1k_s, "
     "round(m.best_time_5000m) b5k_s FROM activities a JOIN activity_metrics m "
     "ON a.activity_id = m.activity_id WHERE a.sport_group = 'running' "
     "AND (m.best_time_1000m < 150 OR m.best_time_5000m < 900) ORDER BY m.best_time_1000m LIMIT 20"),
    ("running best efforts",
     "SELECT count(*) runs, count(best_time_5000m) with_5k, round(min(best_time_5000m)) "
     "fastest_5k_s, round(min(best_time_1000m)) fastest_1k_s "
     "FROM activity_metrics WHERE sport_group = 'running'"),
    ("streams",
     "SELECT count(*) samples, count(distinct activity_id) activities FROM activity_streams"),
    ("daily metrics",
     "SELECT count(*) days, min(date) first_day, max(date) last_day, count(resting_hr) with_rhr, "
     "count(sleep_s) with_sleep, count(vo2max_running) with_vo2 FROM daily_metrics"),
    ("training load, latest 3 days (all sports)",
     "SELECT date, round(daily_trimp, 1) trimp, round(acute, 1) acute, round(chronic, 1) chronic, "
     "round(acwr, 2) acwr, round(form, 1) form FROM training_load "
     "WHERE sport_group = 'all' ORDER BY date DESC LIMIT 3"),
    ("volume rows", "SELECT count(*) rows_, count(distinct sport_group) groups FROM volume"),
]


def run_query(athena: Any, sql: str, output: str) -> tuple[list[str], list[list[str]]]:
    qid = athena.start_query_execution(
        QueryString=sql,
        QueryExecutionContext={"Database": DATABASE},
        ResultConfiguration={"OutputLocation": output},
    )["QueryExecutionId"]
    while True:
        status = athena.get_query_execution(QueryExecutionId=qid)["QueryExecution"]["Status"]
        if status["State"] in ("SUCCEEDED", "FAILED", "CANCELLED"):
            break
        time.sleep(1.5)
    if status["State"] != "SUCCEEDED":
        raise RuntimeError(status.get("StateChangeReason", status["State"]))
    rows = athena.get_query_results(QueryExecutionId=qid)["ResultSet"]["Rows"]
    table = [[c.get("VarCharValue", "") for c in r["Data"]] for r in rows]
    return table[0], table[1:]


def main() -> None:
    out_path = Path(sys.argv[1]) if len(sys.argv) > 1 else None
    account = boto3.client("sts", region_name=REGION).get_caller_identity()["Account"]
    output = f"s3://garmin-analytics-artifacts-{account}/athena-results/"
    athena = boto3.client("athena", region_name=REGION)
    lines: list[str] = []

    dynamo = boto3.resource("dynamodb", region_name=REGION).Table(STATE_TABLE)
    last = dynamo.get_item(Key={"pk": "PROCESSING", "sk": "last_run"}).get("Item")
    lines.append(f"LAST PROCESSING RUN: {dict(last) if last else 'none recorded'}")
    failed = dynamo.query(
        KeyConditionExpression=boto3.dynamodb.conditions.Key("pk").eq("PROCESSING_FAILED")
    )["Items"]
    lines.append(f"ACTIVITIES THAT FAILED VALIDATION: {len(failed)}")
    for item in failed[:10]:
        lines.append(f"  {item['sk']}: {item.get('reason', '')[:150]}")

    for title, sql in QUERIES:
        lines.append(f"\n== {title}")
        try:
            header, rows = run_query(athena, sql, output)
            lines.append(" | ".join(header))
            lines.extend(" | ".join(r) for r in rows)
        except Exception as exc:  # noqa: BLE001 - report and continue with the next query
            lines.append(f"QUERY FAILED: {exc}")

    text = "\n".join(lines)
    if out_path:
        out_path.write_text(text, encoding="utf-8")
    print(text)


if __name__ == "__main__":
    main()
