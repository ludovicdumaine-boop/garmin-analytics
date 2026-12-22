# P3 Design — Local Dashboard

Status: **v0.2 — approved; P3.1 written.** Decisions (§10) are closed. Notes recorded during P3.1:
- Ingestion now also writes `INGESTION/last_run` in the sync-state table, so the Sync page can show the last ingestion run without scanning the table.
- The dashboard reads its settings from `dashboard.env` (git-ignored): the bucket name and the profile name. It uses `GARMIN_AWS_PROFILE`, never `AWS_PROFILE`, so it cannot pick up an administrator profile by accident.
- Checking whether a stream file exists uses a prefix listing, because a prefix-restricted ListBucket permission makes S3 answer 403 (not 404) for a missing key.
- `infra/environments/prod/terraform.tfvars` (git-ignored) now holds the Terraform inputs, so `terraform apply` needs no `-var` arguments.

Scope (architecture §3.6, §11): the dashboard IAM role, the `datalake/` read module, and a local Streamlit app with Overview, Activities, Trends and Sync pages. Records, recommendations, recovery and settings are P4.

## 1. How it runs

- **Start:** `scripts\run_dashboard.cmd`, one command. It opens `http://localhost:8501`. Closing the window stops it. Nothing runs or costs anything while it is closed.
- **Environment:** a Python 3.12 virtual environment in `%LOCALAPPDATA%\garmin-analytics\venv`, created on first start. It is deliberately not inside the repository, because Google Drive locks files in virtual environments (as it did during the Lambda builds).
- **Dependencies:** streamlit, polars, plotly, pyarrow, pyiceberg (Glue), boto3, plus the repo's `analytics` and `common` packages installed from source.
- **Network:** Streamlit listens on `127.0.0.1` only, with usage statistics switched off (`.streamlit/config.toml`).
- **Data on the PC:** data is held in memory only (`st.cache_data`) and never written to disk (FR-16.3). A **Refresh data** button clears the cache; otherwise it expires after 15 minutes.

## 2. Access to AWS

A dedicated IAM role, `garmin-analytics-dashboard` (new Terraform module `dashboard_access`). You reach it with a named profile in `~/.aws/config`:

```
[profile garmin-dashboard]
role_arn = arn:aws:iam::<account>:role/garmin-analytics-dashboard
source_profile = default
region = eu-central-1
```

- **Trust:** only your own IAM identity may assume the role (decision 1). Maximum session 12 hours; botocore renews credentials automatically.
- **What the role can do (and nothing else):**

| Area | Access |
|---|---|
| S3 | read `lake/*` and `validated/activities/*`; list the bucket under those prefixes. No access to `raw/*`. |
| KMS | decrypt with the data key |
| Glue | read the `garmin_analytics` database and its tables |
| DynamoDB | read `sync-state`; read and write `settings`, `pr-overrides` (used in P4) and `sync-requests` |
| EventBridge | `PutEvents` on the default bus, only with source `garmin-analytics.ui` |

- **Iceberg reads need explicit credentials.** pyiceberg reads data files through pyarrow, which may not understand a profile that assumes a role. The `datalake/` module therefore resolves the profile with boto3 and passes the temporary keys to pyiceberg explicitly. It rebuilds the catalog every 30 minutes, before the keys expire. I will prove this works first (§7, step P3.1), because the rest depends on it.

## 3. The `datalake/` module

The only code that touches AWS from the dashboard. Pages receive plain Polars DataFrames and never see boto3 or pyiceberg.

| Function | Reads | Size |
|---|---|---|
| `activities()` | `activities` joined with `activity_metrics` | ~2,200 rows |
| `daily_metrics()` | `daily_metrics` | ~4,400 rows |
| `training_load()` | `training_load` | ~35,000 rows |
| `volume()` | `volume` | ~1,800 rows |
| `activity_stream(activity_id)` | one small `validated/.../streams.parquet` | ~700–5,000 rows |
| `sync_status()` | `sync-state` (last sync, last processing run, failed activities) | a few items |
| `request_sync()` | writes a `sync-requests` item and sends `SyncRequested` | – |

- **Streams do not come from the Iceberg table.** Stage A already writes one small Parquet file per activity, so the detail page reads that file directly. This avoids scanning the 1.7-million-row `activity_streams` table to show one activity. The path is built from the activity's start date.
- **The four aggregate tables are small,** so they are loaded whole and filtered in memory. Each is a handful of Parquet files, and I expect the start-up load to take a few seconds (a target, to be measured in P3.1).

## 4. Pages

All values are metric: km, m, min/km for running and hiking, km/h for cycling and mountain biking. The interface is in English (decision 3). Every chart that depends on heart rate shows a coverage note, such as "load based on 112 of 138 activities", because of the gaps in your data (section 6).

### Overview
- **Today:** acute load, chronic load, ACWR and form for all sports. ACWR is shown against the commonly cited 0.8–1.3 band, labelled "indicative" (decision 4).
- **Freshness:** last sync, latest activity date, last processing run. A warning appears if the last sync is more than 36 hours old.
- **This week against last week:** distance, duration, elevation and activity count per sport, with deltas.
- **Last 90 days:** daily TRIMP bars with the acute and chronic lines.

### Activities
- **List:** filters for sport, date range, minimum distance and duration, intensity class and a name search. Sortable columns: date, sport, name, distance, duration, elevation, average HR, TRIMP, intensity, stream status.
- **Detail (click a row):**
  - summary tiles
  - HR, pace or speed, and elevation charts, with min/max-preserving downsampling to about 1,500 points
  - time in zones, with a note on whether it comes from Garmin's per-activity figures or from your current zones
  - per-km splits (pace and average HR), computed from the stream
  - the best efforts of the activity
  - the route (decision 2)
- **Limits:** Garmin's device laps are not stored (Stage A reads only the per-second records), so splits are per kilometre. Activity notes are not stored either. Activities without an original file show the summary only.

### Trends
Shared controls: sport (all, running, cycling, mountain biking, hiking, other) and window (4 weeks, 3, 6, 12 months, all, custom; default last 12 months, decision 5).
- **Volume:** weekly or monthly distance, duration, elevation and count, stacked by sport; rolling 7- and 28-day volume; week-over-week and month-over-month deltas; year-over-year comparison by month.
- **Intensity:** share of easy, moderate and hard sessions per month; time in zones per month.
- **Load:** acute, chronic, ACWR and form over time, with the share of activities that contribute TRIMP.
- **Heart rate:** Garmin's resting HR with a 7-day rolling average, and average HR per sport.
- **Pace and speed:** running best times for 1 km, 5 km, 10 km and half marathon over time; cycling and mountain-bike average speed; hiking moving pace against elapsed pace; best-effort curves (best speed for 1, 3, 5, 10, 20 and 60 minutes).
- **Elevation:** gain per week and per sport; gain per km.
- **VO2 max:** Garmin's running and cycling estimates.

### Sync
- **Status:** last ingestion run (time, mode, downloaded, failed), last processing run, activities that failed validation.
- **Sync now:** sends the `SyncRequested` event. Ingestion starts, and its manifest triggers processing as usual. The page shows progress by re-reading the status. If a run is already active, the lock makes the new one exit immediately and the page says so.

## 5. Requirements coverage

| Requirement | P3 | Notes |
|---|---|---|
| FR-5 volume | Yes | all three parts |
| FR-6 intensity | Yes | zones come from Garmin, not editable until P4 (settings) |
| FR-7 heart rate | Partly | resting HR trend and per-activity profiles. HR decoupling is deferred; HRV does not exist in your data |
| FR-8 pace and speed | Mostly | terrain split and elevation-adjusted hiking pace are deferred |
| FR-9 elevation | Mostly | grade distribution is deferred |
| FR-10 load | Mostly | Garmin's own training-load figures are not stored (P4 question) |
| FR-11 recovery | P4 | |
| FR-12 performance | Partly | VO2 max and the form line. Critical speed and efficiency trends are deferred |
| FR-13, FR-14 | P4 | |
| FR-15 | Mostly | Overview, Activities, Trends, Sync. Records, Recommendations and Settings are P4; laps and notes are not available |
| FR-16.2, FR-16.3, FR-15.7 | Yes | |

## 6. Known data limits the dashboard has to show

- **TRIMP coverage.** TRIMP exists for 70–90% of activities in most years but is almost absent in 2014 and 2022–2023 (no HR recording). Load and ACWR for those years are not comparable, so the coverage figure is shown next to them.
- **Sparse resting HR and sleep.** Resting HR exists on about 75–140 days a year; sleep mostly for 2015–2018. Trend charts draw gaps and do not interpolate.
- **No HRV, Body Battery or stress** in your data.
- **Mis-tagged and mis-dated activities.** Activity 571545512 is tagged as running but looks like a ride. The activity dated 2000-01-01 is left out of the aggregates. Fixing records is the P4 override.

## 7. Delivery steps (each ends with something you can run)

1. **P3.1 — access and data layer. Done and verified.** The role, the profile, `datalake/` and `scripts/run_dashboard.cmd verify` all work. Measured: tables 21 s in total sequentially (the first, `activities`, 16.5 s), one stream 1.0 s. All three "must be refused" checks passed. P3.2 reads the tables in parallel to shorten the start-up.
2. **P3.2 — Overview and Sync. Done and run.** Pages are `views/overview.py` and `views/sync.py`, routed by `app.py`; shared code is in `dashboard_core/`. Compaction now records itself under its own key (`COMPACTION/last_run`), because it was overwriting the last processing run.
3. **P3.3 — Activities. Done and run.** `views/activities.py`, `dashboard_core/activity_logic.py`. Click a row (or use the "Or pick an activity" box) to open an activity. Splits count moving time only (pauses over 30 s that cover no distance are left out).
3b. **Terrain elevation (added after P3.3). Done: deployed, backfilled (2,079 activities with terrain, 131 without GPS) and checked on the dashboard.** Garmin's barometric altitude drifts by 100–300 m in some activities and has spikes of tens of m/s, which inflates elevation gain (an offline check on the 10 newest activities, `dist/terrain_check.py`, showed this). A separate Lambda, `garmin-analytics-terrain` (`src/terrain`, `scripts\build_terrain.cmd`, `infra/modules/compute/terrain.tf`), looks up the terrain height under each GPS point in the public Mapzen Terrain Tiles (AWS Open Data, zoom 14) and stores:
   - `validated/activities/yyyy/mm/<id>/terrain.parquet`: one terrain height per stream row;
   - `lake/terrain/summary.json`: per activity, terrain gain and loss, Garmin's samples counted with the same method, the average offset and the rms difference.
   Gain uses a 5-sample moving average and a 3 m minimum climb (`TERRAIN_SMOOTH_SAMPLES`, `TERRAIN_MIN_CLIMB_M`; changing a setting recomputes everything). Garmin's reported gain stays unchanged beside it; both are shown. Activities without GPS get no terrain data. Triggers: `validated/_index.json` is written (processing progress), a daily 05:30 safety run, and `{"mode": "recompute"}`. The results are plain files, not Iceberg tables: this Lambda then needs no pyiceberg (about 220 MB with it), and the dashboard reads one small JSON. Trends can offer a choice of source later.
4. **P3.4 — Trends. Done and run.** `views/trends.py`, `dashboard_core/trends_logic.py`. Every trend is computed in memory from the activities table (so any window, sport and week/month works, and elevation can come from either source); load, resting HR and VO2 max come from `training_load` and `daily_metrics`. Running best paces faster than 2:30 /km are left out as implausible (mis-tagged rides) until the P4 override. Elevation from the terrain model uses Garmin's figure for activities without GPS.

## 8. Testing

- **Unit tests,** on Python 3.12 where pyarrow is needed: per-km splits, downsampling, pace formatting, window and sport filters, week-over-week deltas, coverage figures.
- **Page smoke tests** with Streamlit's `AppTest`, using a fake `datalake` that returns small hand-built DataFrames. They check that every page renders, filters work and empty data is handled.
- **Access test:** `verify_dashboard_access.py` against real AWS, run by hand.

## 9. Risks

| Risk | Handling |
|---|---|
| pyiceberg cannot read S3 through the role | Explicit temporary credentials (§2), proven in P3.1 before anything else |
| Python 3.12 wheels missing for a dependency | Checked in P3.1; all of these libraries publish 3.12 wheels for Windows |
| Start-up slower than a few seconds | Measured in P3.1. If it is slow, read Parquet files directly rather than through Iceberg |
| Map tiles reveal the viewed area to a third party | Off by default (decision 2) |

## 10. Decisions (closed)

1. **Role trust:** only the IAM user `arn:aws:iam::341766155085:user/Ludovic`.
2. **Route map:** a line with no background by default, with an optional street-map checkbox (tiles from CARTO/OpenStreetMap).
3. **Interface:** English, metric units.
4. **ACWR band:** the 0.8–1.3 reference band is shown on the Overview, labelled indicative.
5. **Default window:** last 12 months, with "all time" selectable.
