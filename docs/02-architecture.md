# Architecture — Personal Sports Analytics Platform

Status: **v1.0 — as built (P1 to P5 done).** Sections 1–5 describe the design as of v0.5; the additions made since are listed here and detailed in the phase documents (04 to 07).

v1.0 additions:
- **Terrain elevation (P3, docs/05 §7 step 3b).** A fourth Lambda, `garmin-analytics-terrain`, looks up the ground height under each GPS point in the public Mapzen Terrain Tiles (AWS Open Data) and stores it next to Garmin's barometric altitude (`terrain.parquet` per activity, `lake/terrain/summary.json`). Triggered when processing saves progress, and daily at 05:30.
- **Settings and corrections (P4, docs/06).** The dashboard writes settings (heart-rate zones, values for TRIMP, intensity thresholds) and activity corrections (sport, excluded from records) to DynamoDB, and sends `RecomputeRequested` (`scope: all` for settings, `scope: changed` for a sport correction). Processing reads both at the start of each run.
- **Records, recovery and recommendations are computed in the dashboard** from the prepared tables (no extra AWS component).
- **Alerts (P5, docs/07).** One SNS topic with an e-mail subscription and six CloudWatch alarms (§6).
- **CI** runs the tests on GitHub Actions without AWS access; the P1 deployment role was removed. Deployment stays local (`scripts\build_*.cmd`, `terraform apply`).
- **Ingestion** now stores edits made in Garmin within the last 30 days (FR-2.2) and retries failed downloads weekly.

v0.5 changes:
- **Dashboard runs locally.** It is started on the owner's PC on demand. The ALB, Cognito and Fargate are removed, and an on-demand AWS-hosted dashboard is kept as a documented upgrade path (§9).
- **Analytics are precomputed.** The processing pipeline computes everything after each sync and the dashboard only reads prepared tables. DuckDB and Polars are no longer used in AWS.
- **Ingestion is documented as built (P1).** It uses the Garmin Connect Personal API, zip-packaged Lambdas, a DynamoDB run lock, rate-limit handling, and a backfill of daily metrics in 28-day windows.
- **Cost estimate corrected.** Earlier estimates omitted the public IPv4 charge on the ALB. The current design has no ALB, and its estimate is ~$3–5/month (§8).

Companion to `01-functional-requirements.md` and `03-coding-standards.md`.

## 1. Design principles

- **Personal scale.** One user, about 2,200 activities and a few thousand days of wellness data. Low cost and low operations effort come first.
- **Serverless backend, nothing running between syncs.** All ingestion and processing runs in Lambda functions triggered by events or schedules. No server runs between syncs, and AWS exposes no public endpoint.
- **Data is prepared once, read many times.** Every analytic is computed in AWS after each sync and stored as a table. The dashboard only reads and displays.
- **Decoupled by contract.** Ingestion writes only to the raw zone. Processing never talks to Garmin. Analytics are pure functions with no AWS dependency. Everything downstream of the raw zone can be rebuilt from it.
- **Encrypted everywhere.** S3, DynamoDB and logs are encrypted at rest, and all traffic uses TLS.
- **Open formats.** Curated data is stored as Apache Iceberg tables catalogued in Glue, so Athena, pyiceberg or any Iceberg engine can read it.

## 2. High-level flow

```
Garmin Connect Personal API  (personal API key → 24-hour bearer token)
        │
        ▼
[Ingestion Lambda]  ◄── EventBridge Scheduler (daily) / "SyncRequested" event / manual invoke
        │  writes raw files + sync manifest
        ▼
S3 RAW zone  (immutable, versioned)
        │  manifest object created → EventBridge rule
        ▼
[Processing Lambda]
   Stage A  parse original files, validate → VALIDATED zone (Parquet)
            + per-activity values (time in zones, TRIMP, best efforts)
   Stage B  MERGE → CURATED zone (Iceberg tables, Glue catalog)
   Stage C  recompute aggregates (volume, load/ACWR, recovery, PRs) → curated tables
        │
        ▼
S3 CURATED zone  ──►  [Athena]  ad-hoc SQL (optional)
        │
        │  read over TLS with the owner's AWS credentials (read-only role)
        ▼
[Streamlit dashboard on the owner's PC]  started on demand, stopped when closed
        │  writes settings / PR overrides, publishes "SyncRequested"
        ▼
DynamoDB (operational state)          [Compaction Lambda] weekly, on curated tables
```

Handoff contract:
1. **Ingestion** writes only the raw zone, the sync manifest, and its DynamoDB state (bookmark, run outcome, run lock).
2. **Manifest creation** under `raw/manifest/` triggers processing through an EventBridge rule on S3 object creation.
3. **Processing** reads raw, writes validated and curated, and never calls Garmin.
4. **The analytics package** is pure Python functions with no AWS, Iceberg or S3 imports. Processing calls it.
5. **The dashboard** reads curated tables only. Its writes are limited to DynamoDB settings and PR overrides, plus a `SyncRequested` event on the default event bus.

## 3. Components

### 3.1 Ingestion (implemented in P1)

**Authentication**
- **API key:** a Garmin Connect Personal API key is stored in the existing Secrets Manager secret `GarminLD`. The secret is JSON-wrapped as `{"GarminLD": "<key>"}`, and the reader accepts both that form and a raw string.
- **Bearer token:** the key is exchanged at `POST /personalapitoken-service/personal-api/personal-api-key/token` (header `Authorization: ApiKey <key>`) for a 24-hour JWT. The JWT is cached in `garmin-analytics/garmin-bearer-token` and reused while it has more than one hour of validity left.
- **Key expiry:** keys expire after 30 days to one year. An expired key surfaces as HTTP 401 on the exchange.

**Endpoints.** Paths are taken from Garmin's official Python client (`github.com/garmin/connect-personal-api-python`):
- activity list: `/activitylist-service/activities/search/activities`
- original activity file (ZIP): `/download-service/files/activity/{id}`
- daily ranges for six metrics: daily summaries, sleep, Body Battery, HRV, VO2 max, weight

Training readiness and training status have no Personal API endpoint.

**Rate limit.** Garmin allows 100 requests per account per rolling window of about one minute. It reports `{"count", "limit", "retryInSeconds"}` and a `Retry-After` header. The client handles this in three ways:
- Requests are spaced at least 1 second apart.
- HTTP 429 and 5xx responses are retried up to 5 times, waiting `Retry-After` + 1 s when present and otherwise backing off exponentially.
- Permanent errors (4xx) are not retried.

**One run at a time.** Each run takes a conditional-write lock item in the sync-state table before any Garmin call. The lock has a 960 s TTL, longer than the 900 s Lambda timeout. A run that finds the lock held exits immediately. This replaces reserved concurrency: the account's concurrency limit of 10 cannot reserve any.

**Raw zone layout**
```
raw/garmin/activities/{yyyy}/{mm}/{activity_id}/metadata.json    activity summary from the list
raw/garmin/activities/{yyyy}/{mm}/{activity_id}/activity.zip     original file as returned (usually FIT)
raw/garmin/activities/{yyyy}/{mm}/{activity_id}/activity.nofile  marker: Garmin has no original file (404)
raw/garmin/daily/{metric}/{window_start}.json                    one metric over one 28-day window
raw/manifest/{run_id}.json                                       sync manifest (processing trigger)
```
The per-day files under `raw/garmin/daily_metrics/` came from early P1 runs and are superseded. Processing ignores them.

**Backfill and incremental behaviour**
- **Activities:** a backfill walks the whole activity list. Activities already stored cost one S3 HEAD and do not count toward the cap of 500 downloads per run, so repeated backfill runs progress until `activities_complete`.
- **Daily metrics:**
  - History is fetched in fixed 28-day windows anchored on 2000-01-03, so each window keeps the same S3 key across runs.
  - Windows are fetched newest first, back to the month of the oldest stored activity.
  - A finished window is stored once. Windows overlapping the last 7 days are re-fetched on every run to absorb Garmin's corrections.
  - A run stops after 400 calls. Further backfill runs continue until `daily_history_complete`.
- **Incremental runs:** they fetch activities newer than the bookmark minus 3 days, plus the recent daily windows (about 12 calls).

**Packaging and invocation**
- **Packaging:** a zip package for the Python 3.12 runtime (x86_64), built by `scripts/build_ingestion.cmd`. The script builds in `%TEMP%` to avoid Google Drive file locks and uses Linux wheels. No Docker or ECR is used.
- **Invocation:**
  - EventBridge Scheduler daily at 03:00 (Europe/Paris)
  - an EventBridge rule on `source=garmin-analytics.ui`, `detail-type=SyncRequested` (the dashboard's "Sync now")
  - a manual `aws lambda invoke --invocation-type Event`
- **Async invocations:** these are retried twice by Lambda on failure. The run lock and idempotent writes make those retries safe.
- **Networking:** no VPC.

**Open item.** Three old activities (19438854, 26948221, 106793247) return HTTP 500 on download on every attempt. Their summaries are stored. Excluding them is deferred.

### 3.2 Storage — three-zone lake (single S3 bucket)

Encryption is SSE-KMS with a dedicated customer-managed key. Versioning is on, and the bucket policy denies unencrypted and non-TLS requests. Public access is blocked.

- **Raw** (`raw/`): immutable source of truth (§3.1). Kept forever.
- **Validated** (`validated/`): Parquet written by processing Stage A, one file per activity for summary plus streams. A file that fails validation never reaches curated.
- **Curated** (`lake/`): Iceberg tables in the Glue database `garmin_analytics`. Schemas are created and evolved by pyiceberg; Glue crawlers are not used.

| Table | Grain | Content |
|---|---|---|
| `activities` | activity | sport, start, duration, distance, elevation, HR summary, `deleted` flag |
| `activity_streams` | sample | time, position, HR, speed, altitude, cadence, power; not partitioned (see P2 design §9) |
| `daily_metrics` | day | resting HR, HRV, sleep, Body Battery, stress, VO2 max, weight |
| `activity_metrics` | activity | time in HR zones, TRIMP, intensity class, best efforts |
| `training_load` | day × sport | acute and chronic load, ACWR, form (chronic − acute) |
| `volume` | week × sport | distance, duration, elevation, count, calories |
| `recovery` | day | fatigue and recovery status inputs and result |
| `personal_records` | record | current and previous PRs, with activity link |

Exact schemas are part of the P2 design.

Small files from daily syncs are merged by the weekly compaction Lambda (`rewrite_data_files` + `expire_snapshots`), which has its own staleness alarm.

### 3.3 Operational state (DynamoDB, on-demand, SSE, point-in-time recovery)

- `garmin-analytics-sync-state`: bookmark (`BOOKMARK/v1`), run outcomes (`RUN#<id>/outcome`), run lock (`RUN_LOCK/v1`)
- `garmin-analytics-settings`: HR zones, Z2 threshold, sport preferences
- `garmin-analytics-pr-overrides`: PRs invalidated by the user
- `garmin-analytics-sync-requests`: "Sync now" request records (TTL 24 h)

### 3.4 Processing (P2)

- **Runtime:** a Lambda zip package, no VPC. Dependencies are `pyiceberg`, `pyarrow`, `fitdecode` and `pydantic`; no Polars or DuckDB.
- **Package size:** will be measured at the start of P2, against the 250 MB unzipped limit. If it does not fit, the fallback is a container image built in AWS with CodeBuild.
- **Trigger:** the manifest-arrived EventBridge rule, created in P1 with its target added in P2. A DynamoDB run lock (same pattern as ingestion) keeps runs sequential.
- **Stage A, raw → validated, new or changed activities only:**
  - unzip the original file and parse it with `fitdecode`
  - validate with Pydantic models
  - write validated Parquet
  - compute per-activity values from the stream: time in zones, TRIMP, best efforts, intensity class
  - flag activities that fail validation in DynamoDB without blocking the others
- **Stage B, validated → curated:** a pyiceberg MERGE keyed on the activity ID or date. It is idempotent, and deletions set `deleted = true`.
- **Stage C, aggregates:** a full recompute of `training_load`, `volume`, `recovery` and `personal_records` from `activity_metrics` and `daily_metrics`. These tables hold a few thousand rows and are computed with plain Python and pyarrow.
- **Settings changes:** when HR zones or PR overrides change, the dashboard publishes `RecomputeRequested`, and processing re-runs Stages A (per-activity values only) and C.

### 3.5 Analytics package

`src/analytics/` holds pure functions on plain Python data or pyarrow tables, with no AWS, Iceberg or S3 imports. Every published formula carries a citation in its docstring and a worked-example test: TRIMP, exponentially weighted acute and chronic load, ACWR, and Naismith correction.

### 3.6 Dashboard (local, P3)

- **How it runs:** a Streamlit app on the owner's PC. It is started with `scripts/run_dashboard.cmd` and stopped by closing it. It listens on `localhost` only and has nothing to host or pay for while closed.
- **Data access:** it reads curated tables through a `datalake/` module (pyiceberg with the Glue catalog, then pyarrow). It can use Polars locally for filtering and charts, because no package-size limit applies on the PC.
- **Credentials:** an AWS CLI profile assumes a dedicated IAM role, `garmin-analytics-dashboard`, managed in Terraform. No credentials are kept in the repo or the app.
- **Role permissions:**
  - read `lake/` and `validated/`, and read Glue metadata
  - decrypt with the data key
  - read and write the settings and PR-override tables
  - `events:PutEvents` on the default bus for `SyncRequested` and `RecomputeRequested`
  - nothing else
- **Local environment:** a Python 3.12 virtual environment, matching the Lambda runtime. Wheels for the PC's current Python 3.15 may not be available for pyarrow and pyiceberg; this will be checked in P3.
- **Data on the PC:** data travels to the PC over TLS and is held in the app's in-memory cache only. It is not written to disk.

### 3.7 Athena (optional)

Athena queries curated tables through Glue at $5 per TB scanned, effectively free at this size. It is used for ad-hoc queries and debugging and needs no dedicated infrastructure.

### 3.8 Security

- **Secrets:** Secrets Manager holds only the API key (`GarminLD`) and the cached bearer token. All other access uses IAM roles.
- **Least privilege:**
  - ingestion: raw prefix, its two secrets, sync-state and sync-request tables
  - processing: raw read, validated and curated write, Glue
  - dashboard role (§3.6)
  - GitHub Actions OIDC role
- **No inbound surface.** Nothing in AWS accepts inbound connections from the internet. The dashboard is local, and Lambdas only make outbound calls.

## 4. Repository layout

```
garmin-analytics/
├── infra/
│   ├── bootstrap/             # Terraform state bucket (created once)
│   ├── modules/
│   │   ├── data/              # S3 lake, KMS, Secrets, DynamoDB, Glue
│   │   ├── compute/           # Lambdas, EventBridge rules and schedules
│   │   ├── dashboard_access/  # IAM role for the local dashboard (P3)
│   │   ├── observability/     # alarms, SNS (P5)
│   │   └── ci/                # GitHub Actions OIDC role
│   └── environments/prod/
├── scripts/                   # build_*.cmd (Lambda zips), zip_lambda.py, run_dashboard.cmd
├── src/
│   ├── common/                # exceptions, structured logging
│   ├── ingestion/             # P1 — Garmin client, sync, raw writer, run lock
│   ├── processing/            # P2 — Stages A, B, C
│   ├── analytics/             # P2 — pure metric functions
│   ├── recommendations/       # P4 — heuristic rules
│   ├── datalake/              # P3 — curated-table reads for the dashboard
│   └── app/                   # P3 — Streamlit dashboard
├── tests/unit/ , tests/integration/
└── docs/
```

Import boundaries are enforced by import-linter:
- `ingestion` imports none of the other platform packages.
- `analytics` has no AWS, Iceberg or S3 imports.
- `datalake` is the dashboard's only path to the lake.

## 5. Infrastructure as code

- **Tool and state:** Terraform, with remote state in S3 bucket `garmin-run-grab` (`use_lockfile = true`).
- **Modules:** `data`, `compute` and `ci` exist (P1). `dashboard_access` comes in P3 and `observability` in P5.
- **Deploying:** build the Lambda zip packages first, then run `terraform apply` with `ingestion_zip_path` (and later `processing_zip_path`) as absolute paths with forward slashes.
- **Encryption and IAM:** all encryption and IAM settings live in Terraform.

## 6. Observability (built in P5)

- **Logs:** structured JSON logs go to KMS-encrypted CloudWatch log groups (90 days).
- **Alarms** (module `infra/modules/monitoring`, SNS topic `garmin-analytics-alerts`, e-mail):

  | Alarm | Fires when |
  |---|---|
  | `garmin-analytics-ingestion-failed` | the ingestion Lambda reports an error (includes an expired or revoked Garmin key, HTTP 401, and a refused token) |
  | `garmin-analytics-processing-failed`, `-terrain-failed`, `-compaction-failed` | that Lambda reports an error |
  | `garmin-analytics-no-sync` | no completed sync for `sync_alert_after_days` (default 7, at most 7) |
  | `garmin-analytics-compaction-stale` | the last compaction is older than `compaction_stale_days` (default 8) |

- **Custom metrics** (namespace `GarminAnalytics`, embedded metric format in the log, no extra permission): `SyncCompleted` and `DaysSinceCompaction`, both written by every completed sync.
- **Run records** in the sync-state table: `INGESTION/last_run`, `PROCESSING/last_run`, `COMPACTION/last_run`, `TERRAIN/last_run`, shown on the dashboard's Sync and Settings pages.

## 7. Testing

- **Unit:** ingestion (already in place), processing transforms, and every analytics function on synthetic data.
- **Integration:**
  - parsing of real FIT fixtures
  - Stage A → B round trip against a local S3-compatible store (MinIO) with Glue stubbed (moto)
- **Smoke, after deploy:** `scripts\smoke_test.cmd` starts a sync and checks that processing and the terrain step follow, that the alert e-mail is confirmed, the state of every alarm, and the dashboard role's access (including the three things it must be refused). `scripts\verify_lake.py` checks the curated tables through Athena.
- **CI:** `.github/workflows/tests.yml` runs the whole suite on Python 3.12 on every push.

## 8. Cost estimate (monthly, eu-central-1)

| Item | Estimate |
|---|---|
| S3 (a few GB) and requests | ~$0–1 |
| KMS customer-managed key and requests | ~$1–1.5 |
| Secrets Manager (2 secrets) | ~$0.80 |
| Lambda, EventBridge, DynamoDB on-demand, Glue catalog | ~$0 |
| CloudWatch Logs | ~$0–1 |
| CloudWatch alarms (6) | ~$0.60 |
| Terrain tiles (public bucket, read from Lambda) | ~$0 |
| Athena (occasional) | ~$0 |
| Data transfer to the PC | ~$0 |
| **Total** | **~$3–5** |

Data transfer to the PC stays within the free 100 GB of internet egress per month.

For comparison, the hosted dashboard options would cost about $30/month on demand or about $37/month always on. Both are dominated by the ALB, including about $7/month for its public IPv4 addresses.

## 9. Deferred option — on-demand AWS-hosted dashboard

This option would be adopted if phone or remote access proves necessary. The prepared tables make it a hosting change only, with no change to the data model.

- **Hosting:** an ECS Fargate service (Arm, 0.25 vCPU, 1 GB) normally scaled to zero, behind an ALB with Cognito authentication. A VPC is required, but the default VPC with public subnets and no NAT is enough.
- **Start:** a Cognito-protected `/start` link routes to a Lambda that scales the service to 1. It serves a "starting…" page that refreshes until the dashboard is up, which is expected to take 1–2 minutes and is not yet measured.
- **Stop:** the app scales its own service to zero after 15 minutes without interaction. A "Stop dashboard" button does the same.
- **Cost:** about $30/month, almost all of it ALB fixed cost, including public IPv4.

## 10. Decisions (closed)

1. Garmin access: **Garmin Connect Personal API** with a personal API key, replacing `garth`/`garminconnect`.
2. Storage: **three-zone S3 lake**. Curated data is Iceberg tables in the Glue catalog, written by pyiceberg.
3. Analytics: **precomputed in AWS after each sync**. The dashboard only reads.
4. Libraries in AWS: **pyiceberg, pyarrow, fitdecode, pydantic, requests**; no Polars or DuckDB in Lambdas.
5. Dashboard: **local Streamlit on the owner's PC**, using a read-only IAM role. ALB, Cognito and Fargate are removed. The on-demand AWS option (§9) is the upgrade path.
6. Lambda packaging: **zip packages** built locally without Docker. CodeBuild is the fallback if a package exceeds 250 MB.
7. Concurrency: **DynamoDB run lock**, because the account concurrency limit is 10 and no reservation is possible.
8. Operational state: **DynamoDB on-demand**.
9. Region: **eu-central-1 (Frankfurt)**.
10. IaC: **Terraform**.
11. Budget: **~$3–5/month** (FR-18.4).

## 11. Delivery phases

1. **P1 — done.** Infrastructure and the ingestion Lambda; full activity and daily-metrics backfill. 3 activities whose download fails with HTTP 500 are retried weekly (P5).
2. **P2 — done.** Processing Stages A–C, the analytics core, compaction (weekly). Processing package 222.9 MB of 250 MB.
3. **P3 — done.** `dashboard_access` role, `datalake/` module, the local dashboard (Overview, Activities, Trends, Sync), and the terrain Lambda.
4. **P4 — done.** Records with corrections, recovery status and recommendations, Settings with recompute.
5. **P5 — done.** Alerts, CI (tests only), smoke test, documentation, FR-2.2 edits and the failed-download retry.
