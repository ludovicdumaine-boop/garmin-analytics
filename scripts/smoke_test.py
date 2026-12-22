"""Check a deployment end to end: sync -> processing -> terrain, alerts, alarms.

Usage (repository root, your normal AWS credentials):
    scripts\\smoke_test.cmd            full check, starts a sync (5 to 20 minutes)
    scripts\\smoke_test.cmd --no-sync  only the alerts and alarms

Changes no data beyond what a normal incremental sync does. Prints PASS, WARN
or FAIL per step and exits with 1 if any step failed.
"""

from __future__ import annotations

import json
import sys
import time

import boto3

REGION = "eu-central-1"
PREFIX = "garmin-analytics"
TOPIC_NAME = f"{PREFIX}-alerts"

session = boto3.Session(region_name=REGION)
lambdas = session.client("lambda")
logs = session.client("logs")
cloudwatch = session.client("cloudwatch")
sns = session.client("sns")
failures = 0


def report(status: str, step: str, detail: str = "") -> None:
    global failures
    failures += status == "FAIL"
    print(f"[{status}] {step}" + (f": {detail}" if detail else ""), flush=True)


def wait_for(function: str, since_ms: int, patterns: dict[str, str], minutes: float) -> tuple[str, str]:
    """First log line after `since_ms` matching one of `patterns` (label -> text)."""
    group = f"/aws/lambda/{PREFIX}-{function}"
    query = " ".join(f'?"{text}"' for text in patterns.values())
    deadline = time.time() + minutes * 60
    while time.time() < deadline:
        time.sleep(15)
        events = logs.filter_log_events(logGroupName=group, startTime=since_ms,
                                        filterPattern=query)["events"]
        for event in events:
            for label, text in patterns.items():
                if text in event["message"]:
                    return label, event["message"].strip()[:300]
    return "timeout", f"nothing within {minutes:.0f} minutes"


def pipeline() -> None:
    started = int(time.time() * 1000)
    lambdas.invoke(FunctionName=f"{PREFIX}-ingestion", InvocationType="Event",
                   Payload=json.dumps({"mode": "incremental"}).encode())
    print("Sync started; waiting for it (up to 6 minutes)...", flush=True)
    label, line = wait_for("ingestion", started, {
        "ok": "Sync run completed", "busy": "Another ingestion run is in progress",
        "error": "[ERROR]"}, 6)
    if label == "busy":
        report("WARN", "Sync", "another sync was running; the pipeline check uses that one")
        label, line = wait_for("ingestion", started, {"ok": "Sync run completed",
                                                      "error": "[ERROR]"}, 15)
    if label != "ok":
        report("FAIL", "Sync", line)
        return
    report("PASS", "Sync", line[:160])

    print("Waiting for processing (up to 15 minutes)...", flush=True)
    label, line = wait_for("processing", started, {
        "ok": "Processing run finished", "error": "[ERROR]"}, 15)
    if label != "ok":
        report("FAIL", "Processing", line)
        return
    report("PASS", "Processing", line[:160])

    print("Waiting for the terrain step (up to 15 minutes)...", flush=True)
    label, line = wait_for("terrain", started, {
        "ok": "Terrain run finished", "busy": "Another terrain run is in progress",
        "error": "[ERROR]"}, 15)
    report("PASS" if label in ("ok", "busy") else "FAIL", "Terrain", line[:160])


def alerts() -> None:
    topics = [t["TopicArn"] for page in sns.get_paginator("list_topics").paginate()
              for t in page["Topics"] if t["TopicArn"].endswith(f":{TOPIC_NAME}")]
    if not topics:
        report("FAIL", "Alert topic", f"{TOPIC_NAME} not found")
    else:
        subs = sns.list_subscriptions_by_topic(TopicArn=topics[0])["Subscriptions"]
        pending = [s for s in subs if s["SubscriptionArn"] == "PendingConfirmation"]
        if not subs:
            report("FAIL", "Alert e-mail", "no subscription")
        elif pending:
            report("WARN", "Alert e-mail", "not confirmed yet: click the link in the AWS e-mail")
        else:
            report("PASS", "Alert e-mail", f"{len(subs)} confirmed subscription(s)")

    alarms = cloudwatch.describe_alarms(AlarmNamePrefix=PREFIX)["MetricAlarms"]
    if not alarms:
        report("FAIL", "Alarms", "none found")
    for alarm in alarms:
        state = alarm["StateValue"]
        status = {"OK": "PASS", "INSUFFICIENT_DATA": "WARN"}.get(state, "FAIL")
        report(status, f"Alarm {alarm['AlarmName']}", state)


def main() -> None:
    if "--no-sync" not in sys.argv:
        pipeline()
    alerts()
    print(f"\n{'All checks passed' if not failures else f'{failures} check(s) failed'}.")
    sys.exit(1 if failures else 0)


if __name__ == "__main__":
    main()
