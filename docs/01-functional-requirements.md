# Functional Requirements — Personal Sports Analytics Platform

Status: **v1.0 — implemented.** Coverage as built:

| Requirement | Status | Notes |
|---|---|---|
| FR-1 authentication | Met | Personal API key; token cached; failures alert (P5) |
| FR-2 activities | Met | Edits within 30 days are re-fetched (FR-2.2); 3 downloads that fail with HTTP 500 are retried weekly; deletions (FR-2.5) not detected |
| FR-3 daily metrics | Partly | Training readiness, training status: no Personal API endpoint. HRV, Body Battery, stress: not present in your data |
| FR-3.3 maintenance | Met | Weekly compaction; stale alarm after 8 days |
| FR-4 scheduling | Met | Daily 03:00 and "Sync now" |
| FR-5 volume | Met | Active calories are stored but not charted |
| FR-6 intensity | Met | Zones from Garmin or your own (Settings) |
| FR-7 heart rate | Partly | Resting HR trend, per-activity HR. Decoupling (FR-7.2) deferred; HRV (FR-7.3) not available |
| FR-8 pace and speed | Mostly | Terrain split (FR-8.2) and elevation-adjusted hiking pace (FR-8.3) deferred |
| FR-9 elevation | Met, extended | Garmin and terrain-model elevation side by side; grade distribution (FR-9.3) deferred |
| FR-10 load | Mostly | Garmin's own training load (FR-10.3) not available in the Personal API |
| FR-11 recovery | Partly | Load and resting HR; no HRV; sleep sparse |
| FR-12 performance | Partly | VO2 max, form; critical speed (FR-12.1) and efficiency (FR-12.3) deferred |
| FR-13 records | Mostly | Running, cycling, mountain biking, hiking (longest, biggest climb); corrections; repeated-trail hiking records deferred to v2; ride best-effort 2 h not computed |
| FR-14 recommendations | Met | Heuristic, advisory, rules and sources shown |
| FR-15 UI | Mostly | Device laps and activity notes are not stored |
| FR-16 security | Met | |
| FR-17 reliability | Met | |
| FR-18 operations | Met | CI runs tests; deployment stays local by choice |

Earlier status: v0.3

v0.3 aligns this document with architecture v0.5:
- Garmin access is through the Personal API key.
- The dashboard runs locally on the owner's PC.
- Analytics are prepared after each sync.
- The budget is now ~$5/month.

v0.2 changes:
- Storage moved to the three-zone S3 Lakehouse.
- Corrections: backfill scope (FR-2.1) and ACWR definition (FR-10.1).
- Additions: endpoint-change failure (FR-1.4), table maintenance (FR-3.3), expanded cycling PRs (FR-13.1).

## 1. Purpose

A single-user platform that ingests sports data from a Garmin Connect account, stores it historically, and provides analysis of training volume, intensity, load, recovery, and performance trends. The analysis is shown in a dashboard that the owner starts on their PC when needed.

## 2. Scope

### In scope
- Automated ingestion from Garmin Connect (activities, daily metrics).
- Sports: running, road cycling, mountain biking, hiking, and any other Garmin-recorded activity type.
- Historical analysis and derived analytics (see §4).
- Dashboard (Streamlit), started on demand on the owner's PC. All data storage, ingestion and processing are hosted on AWS.
- Personal records and training recommendations.

### Out of scope (v1)
- Multi-user support, sharing, or public pages.
- Writing data back to Garmin (workout upload, plan sync).
- Live/training-real-time data streaming (post-workout analysis only).
- Third-party integrations beyond Garmin (Strava, TrainingPeaks) — candidate for v2.
- Nutrition, sleep, and body-composition analytics (Garmin daily wellness data is ingested as raw, but not analyzed in v1 unless noted).

## 3. Data ingestion

### FR-1 — Garmin authentication
- FR-1.1: The platform authenticates with a Garmin Connect Personal API key, stored in AWS Secrets Manager (never in code, packages, or logs). The key is exchanged for a 24-hour bearer token, which is cached and reused until shortly before expiry.
- FR-1.2: Personal API keys expire (30 days to one year). An expired or revoked key (HTTP 401) raises an alert so the owner can create a new key and update the secret.
- FR-1.3: Credential or session failures raise an alert (see §8) rather than silently skipping runs.
- FR-1.4: If a Garmin Connect endpoint changes and causes partial or zero data retrieval, the ingestion job fails visibly with an alert rather than silently recording an empty sync. The raw zone is never written with partial results from a failed endpoint.

### FR-2 — Activity ingestion
- FR-2.1: On first run, perform a **full historical backfill** of all activities currently available in the Garmin account (no year restriction).
- FR-2.2: On subsequent runs, perform **incremental sync**: fetch activities newer than the latest known one, plus re-fetch activities edited or re-uploaded since the last sync.
- FR-2.3: Download the original file for every activity (a ZIP, usually containing a FIT file) and store it unmodified in the **raw zone** before any processing. Activities with no original file are marked so they are not requested again.
- FR-2.4: Store activity metadata (sport, date, duration, distance, HR, elevation, laps, splits) as returned by the Garmin API.
- FR-2.5: Support deletion semantics: an activity deleted in Garmin is flagged `deleted = true` in the curated zone but never physically removed from any zone (audit trail).

### FR-3 — Daily metrics ingestion
- FR-3.1: Ingest daily resting heart rate, HRV (if available), sleep summary, body battery, stress, training readiness, training status, VO2max estimate, and weight (when recorded).
  - *Limitation (Personal API):* training readiness and training status have no endpoint in the Garmin Connect Personal API and are not ingested. Training load and recovery indicators are computed by the platform instead (FR-10, FR-11).
- FR-3.2: Daily metrics are fetched with overlap (re-fetch the last N days each run) to absorb Garmin retro-corrections.
- FR-3.4: The backfill also ingests daily metrics history back to the month of the oldest stored activity, in 28-day windows; completed windows are stored once and never re-fetched.

### FR-3.3 — Data lake maintenance
- FR-3.3.1: A weekly scheduled job runs Iceberg compaction (`rewrite_data_files` + `expire_snapshots`) on all curated tables to prevent small-file fragmentation.
- FR-3.3.2: Compaction success is recorded in DynamoDB and monitored by a CloudWatch alarm; failure to compact within 8 days raises an alert.
- FR-3.3.3: Activities that fail schema validation during processing are flagged in DynamoDB and surfaced in the Settings page for user review; they do not block processing of other activities.

### FR-4 — Scheduling
- FR-4.1: Incremental sync runs automatically on a configurable schedule (default: every 24 hours)
- FR-4.2: A manual "Sync now" trigger is available from the dashboard.
- FR-4.4: Only one ingestion run executes at a time; a run started while another is active exits without calling Garmin.
- FR-4.3: Ingestion is idempotent: re-running a sync never creates duplicates.

## 4. Analytics

All analytics are computed in Python in AWS after each sync and stored as prepared tables; the dashboard reads them and does not recompute. Metrics are computed per sport and globally, over selectable windows (last 1/2/4 weeks, 3/6/12 months, all time, custom).

### FR-5 — Training volume
- FR-5.1: Weekly and monthly distance, duration, active calories, and activity count per sport.
- FR-5.2: Rolling 7-day and 28-day volume; week-over-week and month-over-month deltas.
- FR-5.3: Yearly volume comparison by month.

### FR-6 — Training intensity
- FR-6.1: Time-in-HR-zone distribution per activity and aggregated (zones configurable, default 5-zone %HRmax; Z2 threshold user-configurable).
- FR-6.2: Perceived effort classification (easy / moderate / hard) derived from HR zones and, when present, pace/power.
- FR-6.3: Intensity balance: easy vs hard session ratio over the selected window.

### FR-7 — Heart rate analysis
- FR-7.1: Resting HR trend and 7-day rolling average, with the Garmin-reported value alongside.
- FR-7.2: HR decoupling / aerobic efficiency where comparable HR and pace streams exist (running).
- FR-7.3: HRV trend and baseline deviation (when the watch provides it).
- FR-7.4: Per-activity HR profiles: min, average, max, and time series plot.

### FR-8 — Pace and speed evolution
- FR-8.1: Pace trends for running (per distance band: 5K, 10K, half, custom).
- FR-8.2: Speed trends for cycling/MTB, split by terrain where derivable (MTB: grade/vertical oscillation if available).
- FR-8.3: Hiking moving pace vs elapsed pace, and elevation-adjusted pace (naismith-style correction) as a trend.
- FR-8.4: Best-effort curves (fastest pace sustained for 1, 3, 5, 10, 20, 60 min) per sport, over time.

### FR-9 — Elevation
- FR-9.1: Total elevation gain per period and per sport.
- FR-9.2: Vertical meters per session trend; gain/km ratio.
- FR-9.3: Elevation profile per activity, with grade distribution.

### FR-10 — Training load
- FR-10.1: Short-term load (acute): 7-day exponentially weighted TRIMP or HR-based training impulse. Long-term load (chronic): 28-day exponentially weighted average. Acute:chronic ratio (ACWR) = acute ÷ chronic. Additionally, a 3-month rolling load trend is displayed as a separate long-term context metric (not part of the ACWR calculation).
- FR-10.2: Load per sport, plus combined load.
- FR-10.3: Garmin's own training load figures (when reported) stored and displayed alongside computed values.

### FR-11 — Fatigue and recovery
- FR-11.1: Fatigue indicator: deviation of acute load and RHR above their 28-day baselines, combined into a simple status (fresh / normal / fatigued / high risk).
- FR-11.2: Recovery analysis: RHR + HRV trend in the 24h after hard sessions vs. baseline; sleep duration/quality context.
- FR-11.3: Recovery status displayed for the current day.

### FR-12 — Performance trends
- FR-12.1: Critical-speed / critical-pace estimation from best efforts (running and cycling) with monthly trend.
- FR-12.2: VO2max trend (Garmin estimate) per sport.
- FR-12.3: Efficiency trends (HR at fixed pace bands, running; HR at fixed power/speed bands, cycling).
- FR-12.4: A "form" line: chronic load minus acute load, over time.

### FR-13 — Personal records
- FR-13.1: Automatic PR detection:
  - **Running:** fastest times at standard distances (1K, 1 mile, 5K, 10K, 15K, half marathon, marathon); best-effort pace sustained for 1, 3, 5, 10, 20, 60 minutes.
  - **Road cycling:** longest ride, biggest single-ride elevation gain, max speed, best-effort times over 10 min / 20 km / 40 km / 1 h / 2 h.
  - **Mountain biking:** longest ride, biggest single-ride elevation gain, max speed, best-effort times over 10 min / 20 km / 40 km.
  - **Hiking:** fastest moving pace on repeated trails (manual trail definition in v1: elevation + distance based); biggest single-day elevation gain.
- FR-13.2: PR history with date, activity link, and previous record.
- FR-13.3: Manual override: user can invalidate a PR (e.g., GPS glitch).

### FR-14 — Training recommendations
- FR-14.1: A daily recommendation card: target intensity for the next session based on ACWR, recovery status, and days since last hard session, using published heuristic rules (no black-box ML in v1).
- FR-14.2: Weekly structure suggestion per sport given current volume (e.g. 80/20 easy-hard balance guidance).
- FR-14.3: Warnings when load ramps faster than ~1.3× ACWR or RHR/HRV signal overtraining risk.
- FR-14.4: Recommendations are advisory only, clearly labeled as such, with the metrics that drove them.

## 5. User interface (Streamlit)

- FR-15.1: Pages: Overview (today's status + weekly summary), Activities (list, filter, detail view), Trends (§4 analytics), Records, Recommendations, Sync/Settings.
- FR-15.2: Activity detail: map (from GPS track), splits, HR/elevation/pace streams, laps, notes.
- FR-15.3: Filters: sport, date range, HR zone, duration.
- FR-15.4: Settings: HR zones, Z2 threshold, sport preferences, sync schedule, PR overrides, failed-activity review list (FR-3.3.3).
- FR-15.5: All charts support the selected time window and per-sport/per-global views.
- FR-15.6: A "Sync now" button publishes a sync-requested event to EventBridge and shows last sync status (timestamp, activities ingested, any failures).
- FR-15.7: The dashboard is started on the owner's PC with one command, opens in the browser within seconds, and stops when closed. It costs nothing while not running.
- FR-15.8: Changing HR zones or PR overrides triggers a recompute of the affected prepared tables in AWS.

## 6. Non-functional requirements

### FR-16 — Security
- FR-16.1: The Garmin API key and bearer token in AWS Secrets Manager; IAM least-privilege; no secrets in code, packages, logs, or Streamlit config.
- FR-16.2: The dashboard listens on `localhost` only. It reaches AWS with the owner's AWS CLI profile assuming a dedicated least-privilege IAM role (read prepared data; write settings and PR overrides; publish sync and recompute events). No AWS resource accepts inbound connections from the internet.
- FR-16.3: Personal data leaves AWS only to call Garmin during ingestion, and to the owner's PC over TLS while the dashboard runs. The dashboard keeps data in memory and does not write it to disk.

### FR-17 — Reliability & data
- FR-17.1: Raw Garmin responses and files are retained indefinitely in the raw zone; validated Parquet and curated Iceberg data are always rebuildable from raw.
- FR-17.2: Sync failures are retried with backoff; persistent failures alert the user (§8).
- FR-17.3: Data model changes are additive (no destructive migrations without a documented backup step); Iceberg schema evolution enforces this by design.

### FR-18 — Operations
- FR-18.1: All infrastructure defined as code (Terraform, see architecture doc); one-command deploy/destroy.
- FR-18.2: CI: automated tests (unit for analytics and processing transforms, integration for parsers and Iceberg round-trip) on every commit.
- FR-18.3: Structured logs, metrics (sync success/failure, row counts, compaction last-success), and alarms on failure, schedule miss, compaction staleness, or API key rejection.
- FR-18.4: Total running cost target: **~$5/month**. A hosted dashboard (on demand, ~$30/month) remains an upgrade path if phone or remote access becomes necessary.

## 7. Assumptions (please confirm)

1. Garmin data access: through the official Garmin Connect Personal API with a key the owner creates on Garmin Connect. **Implemented.**
2. Single user (you), single region: **eu-central-1 (Frankfurt). Confirmed.**
3. Historical data: all activities currently in your Garmin account, no external import (spreadsheets, other platforms) in v1. **Confirmed.**
4. Training recommendations are heuristic and advisory; no machine-learning model in v1. **Confirmed.**
5. Dashboard runs locally; budget ~$5/month. If phone access proves relevant, the on-demand AWS-hosted dashboard (architecture §9) will be adopted. **Accepted.**
