# P2 Design — Processing and Analytics Core

Status: **v0.2 — approved and implemented.** Decisions in §8 are closed. §9 records where the implementation differs from v0.1 after inspecting the real stored data.

Scope (architecture §11): processing Stages A–C, the core analytics, and the compaction Lambda.
- Core analytics: volume, intensity, TRIMP, training load / ACWR.
- Deferred to P4: personal records, recovery and recommendations. P2 already computes the best efforts they need.

## 1. Package size (measured)

Linux wheels for CPython 3.12, excluding boto3/botocore, which the runtime provides:

| Component | Unzipped |
|---|---|
| pyarrow 26.0.1 | 171.4 MB |
| zstandard (pyiceberg dependency) | 24.0 MB |
| pyroaring (pyiceberg dependency) | 8.7 MB |
| pyiceberg 0.12.0 | 6.1 MB |
| pydantic + pydantic-core | 6.9 MB |
| other (fitdecode, structlog, tenacity, rich, …) | ~13 MB |
| **Total** | **230 MB** of the 250 MB limit |

The package fits, but with only 20 MB to spare.
- **Freeing space:** the build script will drop `pyarrow/include` (C++ headers), test folders, `*.pyx`/`*.pxd` and `__pycache__`, and must report the final size.
- **If a later dependency exceeds 250 MB:** the fallback is a container image built in AWS with CodeBuild (architecture decision 6).
- **Measurement tool:** `scripts/measure_package.py`.

## 2. Processing Lambda

| Setting | Value |
|---|---|
| Runtime | Python 3.12, zip, x86_64, no VPC |
| Memory | 2048 MB (pyarrow plus parsing; cost is negligible at this volume) |
| Timeout | 900 s |
| Triggers | `raw/manifest/` object created (EventBridge); `RecomputeRequested` event; `{"mode": "continue"}` self-invocation |
| Concurrency | DynamoDB run lock (`PROCESSING_LOCK/v1` in the sync-state table), same pattern as ingestion |

**Backlog handling.** The first run has about 2,200 activities to parse. That is more than 15 minutes of work, since fitdecode is pure Python. My estimate is 1–3 s per activity; this is unmeasured.
- **Per run:** each run processes activities until about 12 minutes have elapsed.
- **Continuation:** it then releases its lock and invokes itself asynchronously with `{"mode": "continue"}`, so the backlog drains without manual runs.
- **Skipping done work:** an activity whose validated Parquet already exists, and whose raw file is unchanged, is skipped. Unchanged means its raw S3 ETag equals the one recorded in the validated summary.
- **Permission:** self-invocation needs `lambda:InvokeFunction` on the function itself.

### Stage A — raw → validated, per new or changed activity

- **Input:**
  - `raw/.../{id}/metadata.json`, the activity summary from the list endpoint
  - `activity.zip`, the original file. A `.nofile` marker means no original file exists.
- **Parsing:**
  - Unzip the original file.
  - A `.fit` file is parsed with fitdecode.
  - A TCX or GPX file (possible for very old uploads) gets `stream_status = "unsupported_format"` in P2. The activity still counts in volume and load, but has no per-second data.
  - A missing original file gets `stream_status = "no_file"`.
- **Stream fields per sample:**
  - from FIT `record` messages: timestamp, latitude and longitude (semicircles converted to degrees), heart rate, speed (`enhanced_speed` preferred), altitude (`enhanced_altitude` preferred), distance, cadence, power, temperature
  - from the `session` message: sport and sub-sport
- **Validation:** Pydantic models check the activity summary and stream records.
  - An activity is rejected if it has no activity ID or start time, or if its timestamps are not increasing.
  - Out-of-range values are cleared and counted, not rejected: heart rate outside 25–250, speed over 30 m/s.
  - A rejected activity is flagged in DynamoDB and does not block the others (FR-3.3.3).
- **Output:**
  - `validated/activities/{yyyy}/{mm}/{id}/summary.parquet`, one row including `raw_etag`, `stream_status` and per-activity metrics
  - `validated/activities/{yyyy}/{mm}/{id}/streams.parquet`
- **Per-activity metrics, computed here** because they need the full stream:
  - time in each HR zone
  - TRIMP (§4.2)
  - best efforts (§4.4)
  - intensity class (§4.3)
  - moving time, and elevation gain from the stream

### Stage B — validated → curated (pyiceberg, Glue catalog)

- **Upsert:** activities processed in this run are written to the curated tables by key. pyiceberg's row-level `upsert` / MERGE is used where available; otherwise the activity's rows are deleted then appended in the same transaction.
- **Deletions:** an activity missing from Garmin's list gets `deleted = true`. Detecting this needs a full activity list, which ingestion produces during backfill, so deletions are handled in P4.

### Stage C — aggregates (full recompute)

`training_load` and `volume` are rebuilt from `activities`, `activity_metrics` and `daily_metrics` with an overwrite. They are small (a few thousand rows) and computed in plain Python and pyarrow, so a full recompute is simpler and safer than an incremental one.

### Daily metrics

`raw/garmin/daily/{metric}/{window}.json` is flattened into one row per date in `daily_metrics`. When two windows cover the same date, the most recently fetched one wins.

## 3. Curated tables (Iceberg, database `garmin_analytics`)

| Table | Key | Partition | Main columns |
|---|---|---|---|
| `activities` | activity_id | none | name, sport_type, sport_group, start_time, start_date_local, duration_s, moving_s, distance_m, elevation_gain_m, avg_hr, max_hr, calories, avg_speed_mps, stream_status, sample_count, values_cleared, deleted |
| `activity_streams` | activity_id, t_offset_s | none | lat, lon, hr, speed_mps, altitude_m, distance_m, cadence, power_w |
| `activity_metrics` | activity_id | none | hr_zone_s_0..5, zone_source, trimp, trimp_method, hr_rest_used, hr_rest_source, hr_max_used, intensity_class, best efforts (see §4.4) |
| `daily_metrics` | date | none | resting_hr, min_hr, max_hr, steps, calories, intensity minutes, sleep (total, deep, light, REM), hrv_last_night_ms, body battery charged/drained, vo2max_running, vo2max_cycling, weight_kg |
| `training_load` | date, sport_group | none | daily_trimp, acute, chronic, acwr, form, activities, activities_with_trimp |
| `volume` | week_start, sport_group | none | iso_week, count, count_with_trimp, distance_m, duration_s, elevation_gain_m, calories, trimp |

`sport_group` maps Garmin activity types onto running, cycling, mountain_biking, hiking, other, and `all` (combined). The mapping table lives in code and can be extended.

## 4. Analytics definitions (pure functions in `src/analytics/`)

### 4.1 Heart-rate zones

- **Default source:** the user's zones as configured in Garmin Connect, read from `/biometric-service/heartRateZones/v2`. Ingestion would store this response in the raw zone, adding one call per run.
- **Fallback when the response has no usable zones:** 5 zones as % of HRmax (50–60, 60–70, 70–80, 80–90, 90–100). HRmax is the highest valid HR in the last 12 months of activities.
- **Overrides:** settings in DynamoDB take precedence. They are edited in P4.

### 4.2 TRIMP (Banister)

`TRIMP = Σ Δt_min × HRr × 0.64 × e^(1.92 × HRr)`, summed per sample, where `HRr = (HR − HRrest) / (HRmax − HRrest)`.
- **Coefficients:** 0.64 and 1.92 are the male coefficients; the female ones are 0.86 and 1.67.
- **Inputs:** HRrest is the resting HR of the activity's day from `daily_metrics`, or else the 28-day median. HRmax is as in §4.1.
- **Activities without HR data:** TRIMP is left empty and counted in a coverage figure. It is not estimated, because an invented load would distort ACWR. The coverage figure is shown on the dashboard.
- **Source:** Banister, E.W. (1991), *Modeling elite athletic performance*. The docstring and a worked-example test will cite it.

### 4.3 Intensity class

From the share of HR time in each zone:
- **hard:** ≥ 15% in Z4–Z5, or ≥ 10 min in Z5
- **easy:** ≥ 80% in Z1–Z2
- **moderate:** everything else
- **unknown:** no HR data

These thresholds are a proposal and will be settings in P4.

### 4.4 Best efforts

- **Time-based:** the highest average speed over 1, 3, 5, 10, 20 and 60 min, using a sliding window over the time-indexed stream.
- **Distance-based:** the shortest time over 1 km, 1 mile, 5 km, 10 km, 15 km, half marathon and marathon for running. Cycling and mountain biking use 20 km and 40 km. Computed with a two-pointer scan over cumulative distance.
- **Samples:** only from the activity's own stream, with no interpolation across pauses longer than 30 s.

### 4.5 Training load and ACWR

- **Daily load:** the sum of TRIMP per day, per sport group and combined.
- **Acute and chronic:** exponentially weighted averages with λ = 2 / (N + 1), using N = 7 for acute and N = 28 for chronic.
- **ACWR:** acute ÷ chronic, left empty until 28 days of history exist.
- **Form:** chronic − acute.
- **Source:** Williams, S. et al. (2017), *Better way to determine the acute:chronic workload ratio?*, BJSM. It will be cited in the code.

### 4.6 Volume

ISO weeks starting on Monday, per sport group and combined. Monthly and yearly views are aggregated from weeks in the dashboard: about 700 rows, so nothing extra is precomputed.

## 5. Compaction Lambda

A weekly EventBridge schedule (Sunday 04:00 Europe/Paris) runs per curated table:
- **Compaction:** small data files are rewritten into larger ones.
- **Snapshot cleanup:** snapshots older than 7 days are expired.
- **Health record:** the outcome is written to DynamoDB (`COMPACTION/v1`). The staleness alarm comes in P5.

It uses the same package as processing.

pyiceberg's support for data-file compaction varies by version. If 0.12.0 lacks it, compaction rewrites a table by reading it and overwriting it, which is acceptable at this size. This will be confirmed during implementation.

## 6. Infrastructure (Terraform additions, module `compute`)

- **Processing Lambda.** IAM permissions:
  - read the `raw/*` prefix
  - read and write `validated/*` and `lake/*`
  - list the bucket
  - KMS encrypt and decrypt with the data key
  - Glue get, create and update for the database and its tables only
  - DynamoDB access to the sync-state and settings tables
  - `lambda:InvokeFunction` on itself
- **Triggers:** a target on the existing `manifest-arrived` rule, and a rule for `RecomputeRequested`.
- **Compaction Lambda:** schedule plus IAM (lake read and write, Glue, KMS, DynamoDB).
- **Packaging:** `scripts/build_processing.cmd` follows the ingestion script, adding the pruning step and a size check.
- **Concurrency:** ingestion, processing and compaction together stay well under the account limit of 10.

## 7. Testing

- **Unit tests:**
  - every analytics function, with worked examples for TRIMP and EWMA/ACWR
  - best-effort scans on synthetic streams
  - zone time
  - sport-group mapping
  - FIT record conversion (semicircles to degrees, preference for enhanced fields)
  - validation rules
- **Integration tests:**
  - parsing a real FIT file
  - a Stage A → B round trip against a local Iceberg catalog (pyiceberg's SQLite catalog with a local folder), so no MinIO or moto is needed for this path

Real FIT files contain GPS tracks of where you live and train, so they must not be committed to git. I propose the integration test reads one from `tests/fixtures/private/` (git-ignored), and is skipped when the folder is empty.

## 8. Decisions (closed)

1. **TRIMP coefficients:** male (0.64 / 1.92). The value is set by the `TRIMP_SEX` environment variable.
2. **HR zones:** Garmin Connect zones. Ingestion stores them at `raw/garmin/profile/heart_rate_zones.json` on every run, at a cost of one call.
3. **Intensity thresholds:** accepted as a starting point.
4. **Activities without HR:** TRIMP is left empty and coverage is shown (`count_with_trimp`, `activities_with_trimp`).
5. **Test fixture:** one real activity is committed: `tests/fixtures/sample_activity.zip` and `sample_metadata.json`, a run from March 2026.

## 9. Implementation notes from the real data

Raw files were inspected in December 2026 to confirm response shapes before writing parsers.

- **Sampling.** The watch uses smart recording: the sample run has 684 samples over 53 minutes. All per-sample calculations weight each sample by the time to the next one. Gaps over 30 s count as pauses.
- **Zone time comes first from Garmin's per-activity figures.** Each activity summary carries `hrTimeInZone_1..5`, computed with the zones set when it was recorded.
  - These are preferred over re-applying today's zones (`zone_source = "garmin_activity"`). Time below Zone 1 is the moving time minus Zones 1–5.
  - The stream with current Garmin zones is the fallback.
  - The current zones are high: Zone 1 starts at 147 bpm, 76% of the 193 bpm HRmax. Applied to old activities, they would put most easy runs below Zone 1.
- **Intensity "easy" includes time below Zone 1.** "Easy" is ≥ 80% of HR time below Zone 3, not only in Zones 1–2.
- **TRIMP when there is no HR stream.** Banister's original formula uses the activity's average HR and duration. It is applied when an activity has an average HR but no stream (`trimp_method = "avg_hr"`). This is the formula's own definition, not an estimate. TRIMP stays empty only when there is no HR at all.
- **Resting HR is sparse.** It is present on about 75–130 days per year from 2016, on almost none in 2022–2023, and not at all before 2016. TRIMP uses fallbacks in this order:
  1. the day's value
  2. median within ±28 days
  3. median within ±365 days
  4. Garmin's zone setting
  5. median of all values
  6. 60 bpm

  The source is stored per activity in `hr_rest_source`.
- **HRmax** is 193, Garmin's `maxHeartRateUsed`.
- **Wellness data available for P4.**
  - No stored day has HRV or Body Battery values, and stress is always zero, so those columns stay empty and stress is not stored.
  - Sleep exists mostly for 2015–2018.
  - VO2 max exists on about 100 days per year.

  The recovery analysis (FR-11) will have to rely mainly on resting HR and training load. This needs a decision in P4.
- **Updates use delete + append in one transaction,** rather than pyiceberg's upsert. The same mechanism serves every per-activity table and it is tested locally.
- **No table is partitioned.** The first real run failed on the month-partitioned `activity_streams`: writing a partitioned table needs `pyiceberg-core`, a 42 MB Rust extension. The processing package is 222.9 MB unzipped, so adding it would reach about 265 MB, over the 250 MB limit. Reading one activity's stream stays cheap: each batch writes consecutive activity IDs, so Iceberg's min/max statistics skip the other files. Revisit if the streams table grows past a few GB, together with the container-image fallback.
- **Recompute** (`RecomputeRequested`) clears the processing index and reprocesses every activity from raw, through as many continuation runs as needed.
- **Best efforts and pauses.** The first full run gave impossible times (1 km in 1 s for 193 activities): Stage A removed pauses from the time axis, but distance can advance across a pause. The rule is now, per gap of more than 30 s between samples:
  - almost no distance gained (at most 0.5 m/s on average, an auto-pause): the pause is removed from the time and the effort carries on
  - real distance gained during the gap (the watch lost the track): the stream is cut and no effort spans it
  - distance going backwards, or implying more than 30 m/s (a GPS jump), also cuts the stream

  A first version cut at every gap, which lost the 5 km effort for runs with a single auto-pause stop.
- **Mis-tagged activity.** Activity 571545512 (2014-06-04) is tagged "running" but covers 16 km in 40 minutes (6.6 m/s), so it is not a run. It gives the impossible running records of 1 km in 98 s and 5 km in 660 s. The fix belongs to the PR override (FR-13.3, P4), because a sport change in Garmin Connect is not picked up (see below).
- **Invalid dates.** Activities dated before 2006-01-01 (one so far: a watch with an unset clock recorded 2000-01-01) stay in `activities` but are left out of `volume` and `training_load`; a warning lists them on every Stage C run. There is no flag column, to avoid a schema change on the live table. Known gap: ingestion writes an activity's `metadata.json` once and skips activities already stored, so later edits in Garmin Connect (date, title, sport) are not picked up. FR-2.2 is only partly implemented.
- **TRIMP coverage varies a lot by year.** It is above 70% in most years, about 20–60% in 2013–2015 and 2019–2021, and almost zero in 2014 and 2022–2023 (no HR recording). Load and ACWR are not comparable across those years; the dashboard must show `activities_with_trimp` next to them.
- **Bucket policy.** pyiceberg writes rely on the bucket's default SSE-KMS and send no encryption header, so a plain "deny unless header is aws:kms" rule refuses them. The rule now denies only when the header is present and not `aws:kms` (`StringNotEquals` plus `Null = false`). A first attempt with `StringNotEqualsIfExists` did not work, because a missing header makes that operator true. This was found on the first real run.
- **New activities during a backfill.** A sync manifest that arrives while processing is already running is skipped, because the run lock is held. The activities it announced are picked up by the next processing run (at the latest after the next daily sync), because each run compares all raw activities with the index.
