# P5 Design — Alerts, CI, smoke test, documentation

Status: **v1.0 — done.** Deployed 21 Dec 2026; the smoke test passed (sync, processing, terrain, confirmed e-mail, alarms, dashboard access). Decisions: 1 alerts to the owner's e-mail address (`alert_email` in the git-ignored terraform.tfvars); 2 alarms as below, but "no successful sync" after **7 days**, adjustable (`sync_alert_after_days` in terraform.tfvars, 1 to 7: CloudWatch evaluates at most 7 days); 3 the repository is on GitHub, CI only tests, the P1 CI role and OIDC provider are removed; 4 both gaps fixed.

Implementation notes:
- "Compaction stale" uses a `DaysSinceCompaction` value written by every completed sync (a missing compaction cannot report itself); threshold `compaction_stale_days` (default 8).
- FR-2.2: an incremental sync now looks back `metadata_recheck_days` (30) and compares the editable summary fields (name, sport, start, distance, duration, elevation, HR, calories, speed, description) with the stored summary; a changed summary is stored again, and its new ETag makes processing re-process the activity. A re-uploaded file gets a new activity id in Garmin, so it arrives as a new activity.
- Failed downloads: every 7 days an incremental sync retries activities that have a summary but no file; after 5 failed attempts they get the "no file" marker. Attempts are kept in the sync-state table (`DOWNLOAD_RETRY/<id>`). A retry never fails the sync.

Scope (requirements FR-1.2, FR-1.3, FR-3.3.2, FR-17.2, FR-18.2, FR-18.3): be told when something breaks, run the tests automatically, check a deployment in one command, and bring the documentation up to date.

## 1. Alerts

One SNS topic, `garmin-analytics-alerts`, with an e-mail subscription (decision 1). Each alarm sends one e-mail when it goes into alarm and one when it recovers.

| Alarm | Fires when | Covers |
|---|---|---|
| Ingestion failed | the ingestion Lambda reports an error | Garmin key expired or revoked (401), token refused, endpoint changes (FR-1.2, FR-1.3, FR-1.4) |
| No successful sync | no completed sync for 7 days (adjustable, 1 to 7) | a schedule that stopped, repeated silent failures (FR-17.2) |
| Processing failed | the processing Lambda reports an error | |
| Terrain failed | the terrain Lambda reports an error | |
| Compaction failed | the compaction Lambda reports an error | |
| Compaction stale | no completed compaction for 8 days | FR-3.3.2 |

- **"Completed" signals:** ingestion and compaction write one CloudWatch metric (`SyncCompleted`, `CompactionCompleted`) at the end of a successful run, in the Lambda's log output (CloudWatch embedded metric format). No new permission, no extra AWS call.
- **Errors:** the standard Lambda `Errors` metric. A run that fails is retried twice by Lambda, so one failure can count up to three errors; the alarm still sends one e-mail.
- **What the e-mail contains:** the alarm name, the time and a link to the log group. Nothing personal.
- **Cost:** 6 alarms at $0.10 a month each, about $0.60 a month. E-mail through SNS is free at this volume.

## 2. CI (FR-18.2)

A GitHub Actions workflow, `.github/workflows/tests.yml`, on every push and pull request:

- Python 3.12 on Ubuntu, installs the dependencies of every package and runs the whole `pytest` suite, including the dashboard tests that need pyarrow (a few minutes).
- No AWS access: the tests use fakes. CI only tests; deployment stays on your PC (`build_*.cmd` and `terraform apply`), because the packages and the Terraform inputs are local.
- **The existing CI role is out of date.** `garmin-analytics-github-actions` was created in P1 for a container deployment (ECR push, Lambda code update) that no longer exists. If CI only tests, the role is not needed (decision 3).

## 3. Smoke test

`scripts\smoke_test.cmd`, run after a deployment. It uses your normal AWS credentials and reports pass or fail for each step:

1. Start an incremental sync and wait for it to complete (or for the lock message if one is already running).
2. Check that processing ran after it, and that the terrain step ran after processing.
3. Run the dashboard access check (`run_dashboard.cmd verify`): identity, table reads, and the three "must be refused" checks.
4. Show the last state of every alarm (all should be OK).

It changes no data beyond what a normal sync does.

## 4. Documentation

- **README:** first-time setup, daily use, deploying a change, the Settings and correction features, troubleshooting (token refused from AWS, recompute status), and what each script does.
- **Architecture (02):** add the terrain Lambda, the settings and corrections flow, the alerts, and an updated cost table.
- **Requirements (01):** mark what is met, partly met or not possible with your data (HRV, Body Battery, training readiness).
- **Design docs 04–06:** final status lines.

## 5. Known gaps (decision 4)

| Gap | Effect today | Fix |
|---|---|---|
| FR-2.2: edits made in Garmin after an activity was synced (name, sport, a re-uploaded file) are not fetched | the old version stays | re-fetch the summaries of the last 30 days on each sync and compare them; download again if changed |
| 3 activities whose file download fails with HTTP 500 (2010–2012) | summary only | retry them once a week; mark them permanently after 5 failures |
| Training load uses the recorded sport until a correction is processed | fixed in P4.3 | — |

## 6. Decisions

1. **E-mail address** for the alerts. AWS sends a confirmation e-mail first, and you have to click the link in it.
2. **Alarms** as in §1: agree?
3. **CI:** is the repository pushed to GitHub (`ludovicdumaine-boop/garmin-analytics`)? If CI only tests, should I **remove the out-of-date CI role** (a Terraform destroy of one IAM role and its policy, and the OIDC provider)?
4. **Known gaps:** include the FR-2.2 re-fetch and the weekly retry of the 3 failed downloads in P5, or leave them for later?

## 7. Delivery steps

1. **P5.1 — Alerts.** Terraform and two small code changes (the completion metrics); build, `terraform apply`, confirm the e-mail.
2. **P5.2 — CI and smoke test.**
3. **P5.3 — Documentation.**
4. **P5.4 — Known gaps** (if chosen).
