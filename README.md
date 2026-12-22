# Garmin Analytics Platform

Personal sports analytics for one Garmin Connect account. AWS ingests the data
every day, stores it historically and prepares the analytics; a Streamlit
dashboard on your PC shows volume, intensity, load, recovery, records and trends.

- Requirements: `docs/01-functional-requirements.md` (with the coverage table)
- Architecture: `docs/02-architecture.md`
- Coding standards: `docs/03-coding-standards.md`
- Phase designs and decisions: `docs/04-p2-design.md` to `docs/07-p5-design.md`

## How it works

```
Garmin Personal API ──► ingestion Lambda (daily 03:00, or "Sync now")
                          │ raw zone: S3 raw/ (activity files, summaries, daily metrics)
                          ▼ manifest
                        processing Lambda ──► validated/ (Parquet) + curated Iceberg tables (Glue)
                          │ progress
                          ▼
                        terrain Lambda ──► terrain elevation per activity
                        compaction Lambda (Sundays 04:00)

Your PC: scripts\run_dashboard.cmd ──► Streamlit on 127.0.0.1 (reads through the dashboard IAM role)
```

Alerts go by e-mail (SNS) when a Lambda fails, no sync has completed for 7 days, or
compaction is more than 8 days old. Cost: about $3–5 a month.

## Daily use

| What | How |
|---|---|
| Open the dashboard | `scripts\run_dashboard.cmd` (opens http://localhost:8501; close the window to stop) |
| Sync now | Sync page → **Sync now** |
| Correct an activity (wrong sport, leave out of records) | Activities → open it → **Correct this activity**. A sport correction is re-processed in AWS within minutes |
| Change heart-rate zones, values for load, intensity thresholds | Settings → **Save and recompute** (about 25 minutes; then **Refresh data**) |
| Fill zones from a threshold test | Settings → "My zones" → **Fill the zones from a lactate threshold HR** |
| Check everything after a change | `scripts\smoke_test.cmd` |

## Deploying a change

From the repository root, in CMD:

```cmd
python -m pytest tests -q
scripts\run_dashboard.cmd test

scripts\build_ingestion.cmd      & REM only if src\ingestion or src\common changed
scripts\build_processing.cmd     & REM only if src\processing, src\analytics or src\common changed
scripts\build_terrain.cmd        & REM only if src\terrain or src\common changed

cd infra\environments\prod
terraform init                   & REM after adding a module or provider
terraform apply                  & REM all inputs are in terraform.tfvars

cd ..\..\..
scripts\smoke_test.cmd
```

Read the plan before typing `yes`: the expected changes are the Lambdas you rebuilt.
Anything to destroy deserves a second look.

## First-time setup (a new account)

1. **Remote state:** `infra\bootstrap` (`terraform init` and `terraform apply`), then put the
   bucket name in `infra\environments\prod\provider.tf`.
2. **Garmin key:** create a Personal API key on Garmin Connect and store it in the Secrets
   Manager secret `GarminLD` (plain text or `{"GarminLD": "<key>"}`). Never commit it.
3. **Inputs:** create `infra\environments\prod\terraform.tfvars` (git-ignored) with
   `lake_bucket_name`, `dashboard_trusted_principal_arn` (your IAM user), `alert_email`,
   and the `deploy_*_lambda` / `*_zip_path` pairs (absolute paths, forward slashes).
4. **Build and deploy:** the three `build_*.cmd` scripts, then `terraform init` and `terraform apply`.
   Confirm the subscription e-mail from AWS.
5. **Backfill:** invoke the ingestion Lambda with `{"mode": "backfill"}` (asynchronously) and
   repeat until its log reports `activities_complete` and `daily_history_complete`.
6. **Dashboard:** add to `%USERPROFILE%\.aws\config`:
   ```
   [profile garmin-dashboard]
   role_arn = arn:aws:iam::<account>:role/garmin-analytics-dashboard
   source_profile = default
   region = eu-central-1
   ```
   Copy `dashboard.env.example` to `dashboard.env`, then `scripts\run_dashboard.cmd verify`.
   The first start creates a Python 3.12 environment in `%LOCALAPPDATA%\garmin-analytics\venv`
   (outside Google Drive, which locks files in virtual environments).

## Scripts

| Script | Does |
|---|---|
| `run_dashboard.cmd` | start the dashboard; `verify` checks its AWS access; `test` runs its tests |
| `build_ingestion.cmd`, `build_processing.cmd`, `build_terrain.cmd` | build a Lambda zip in `dist\` (Linux wheels, built in %TEMP%) |
| `smoke_test.cmd` | sync → processing → terrain, alert e-mail, alarms, dashboard access; `--no-sync` skips the sync |
| `verify_lake.py` | Athena checks on the curated tables |
| `refresh_bearer_token.py` | mint a Garmin token on the PC and store it for the Lambda (see Troubleshooting) |
| `measure_package.py`, `prune_package.py`, `zip_lambda.py` | used by the build scripts |

## Troubleshooting

| Symptom | Likely cause and fix |
|---|---|
| Overview shows "Failed" for the last sync with `Token exchange failed with HTTP 500` | Garmin refused the token request from AWS (seen 17–21 Dec 2026). Run `python scripts\refresh_bearer_token.py` to bridge 23 hours; the Lambda retries itself and logs Garmin's response headers |
| `GarminAuthError` with HTTP 401, ingestion alarm | The Personal API key expired: create a new one on Garmin Connect and update the `GarminLD` secret |
| Settings say "recompute running" for more than an hour | Check `/aws/lambda/garmin-analytics-processing` for `[ERROR]` or "Task timed out" |
| Dashboard: "AWS profile ... was not found" | Add the `garmin-dashboard` profile (setup step 6) |
| Build: files locked | Google Drive sync: pause it, or build again (builds run in %TEMP%) |
| `terraform apply`: module not installed | Run `terraform init` first |

## Tests

`python -m pytest tests -q` runs everything that works on your system Python; the
dashboard and datalake tests need pyarrow and run with `scripts\run_dashboard.cmd test`.
GitHub Actions (`.github/workflows/tests.yml`) runs the whole suite on Python 3.12 on every push.

## Repository layout

```
infra/        Terraform: bootstrap, modules (data, compute, dashboard_access, monitoring), environments/prod
src/          common, ingestion, processing, analytics, terrain, datalake (dashboard data access), app (Streamlit)
tests/        unit tests per package, integration test, fixtures (one real activity)
scripts/      build, deploy checks, dashboard launcher
docs/         requirements, architecture, standards, phase designs
dist/         build output and one-off scripts (git-ignored)
```

## Status

| Phase | Scope | Status |
|---|---|---|
| P1 | Infrastructure, ingestion, backfill | Done |
| P2 | Processing, analytics, compaction | Done |
| P3 | Dashboard (Overview, Activities, Trends, Sync), terrain elevation | Done |
| P4 | Records and corrections, recovery and recommendations, Settings | Done |
| P5 | Alerts, CI, smoke test, documentation, Garmin edits, download retry | Done |
