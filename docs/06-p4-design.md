# P4 Design — Records, recovery, recommendations, settings

Status: **v0.2 — approved.** Decisions (§7): 1 records in the dashboard; 2 both kinds of correction; 3 elevation records from the terrain model; 4 best 1-minute speed as top speed; 5 settings as in §5; 6 hiking repeated-trail records deferred to v2; 7 recovery and recommendation rules accepted as a starting point.

Scope (requirements FR-11, FR-13, FR-14, FR-15.4, FR-15.8): a Records page with manual overrides, a recovery status, a Recommendations page, and a Settings page whose changes recompute the prepared data in AWS.

## 1. What the data allows

| Input | Available | Consequence |
|---|---|---|
| Best efforts per activity (time over distances, speed over durations) | yes, all activities with a file | Records for running and rides |
| Distance, duration, elevation (Garmin and terrain) | yes | Longest and biggest-climb records |
| Max speed | **no** (only average speed is stored) | See decision 4 |
| Training load, ACWR, form | yes, where HR exists | Fatigue and recommendations |
| Resting HR | sparse (about 75–140 days a year) | Used when present, otherwise left out and said so |
| HRV, Body Battery, stress | **no** | FR-7.3 and the HRV parts of FR-11.2 and FR-14.3 cannot be met |
| Sleep | mostly 2015–2018 | Shown as context only when present |

## 2. Records (FR-13)

**Computed in the dashboard,** from the activities table already in memory (about 2,200 rows; a full pass takes well under a second). No new AWS table or Lambda.

- **Running:** fastest 1 km, 1 mile, 5 km, 10 km, 15 km, half marathon, marathon; best pace held for 1, 3, 5, 10, 20, 60 min.
- **Cycling and mountain biking:** longest ride, biggest single-ride gain, best speed over 1 min (instead of max speed, decision 4), 10 min, 1 h; fastest 20 km and 40 km. (2 h is not computed today; it needs one more duration in processing.)
- **Hiking:** biggest single-day gain, longest hike. Repeated-trail records (FR-13.1) are deferred (decision 6).
- **History (FR-13.2):** for each record, every time it was beaten: date, value, activity (opens the Activities detail), previous record.
- **Elevation records** use the terrain model where available (decision 3).

### Overrides (FR-13.3)

Stored in the existing DynamoDB table `garmin-analytics-pr-overrides`, which the dashboard role can already write. One item per activity:

| Kind | Effect | AWS work |
|---|---|---|
| **Exclude from records** | The activity's efforts are ignored by every record | none; the dashboard applies it at once |
| **Correct the sport** (decision 2) | The activity counts as another sport everywhere: volume, load, trends, records | processing reads the overrides and re-processes that activity; aggregates are rebuilt |

Activity 571545512 (the ride tagged as running) is the first use. The Trends page's 2:30 /km filter stays as a safety net.

## 3. Recovery status (FR-11)

A daily status: **fresh / normal / fatigued / high risk**, with the inputs shown.

- **Load signal:** acute load against chronic (ACWR) and form.
- **Resting HR signal:** today's (or the latest within 3 days) resting HR against its 28-day median; used only when at least 7 values exist in those 28 days.
- **Rule (heuristic, advisory):**
  - high risk: ACWR above 1.5, or ACWR above 1.3 together with resting HR 5 bpm or more above baseline;
  - fatigued: ACWR above 1.3, or form below −20 % of chronic load, or resting HR 5 bpm or more above baseline;
  - fresh: ACWR below 0.8 and resting HR not raised;
  - normal: everything else.
- **After hard sessions (FR-11.2):** the resting HR on the day after each hard session against baseline, as a small chart, when enough values exist. HRV is not available.

## 4. Recommendations (FR-14)

A card on a new Recommendations page (and a one-line summary on the Overview). Rules, applied in order; the first that matches decides:

1. Status high risk → **rest or very easy**, "load is rising much faster than you are used to".
2. Status fatigued → **easy**.
3. Last hard session less than 48 h ago → **easy**.
4. Fresh and 3 or more days since a hard session → **hard session possible**.
5. Otherwise → **moderate or easy**, depending on the week's balance (below).

- **Weekly balance (FR-14.2):** share of easy against moderate-or-hard sessions over the last 28 days, against the 80/20 guideline (Seiler), per sport and overall.
- **Warnings (FR-14.3):** ACWR above 1.3 (Gabbett), and resting HR raised for 3 days in a row.
- **Labelling (FR-14.4):** every card says "advisory, based on heuristic rules", lists the rule that fired and the values behind it, and links the sources.
- **Low data:** if fewer than 60 % of the last 28 days' activities have heart rate, the card says load is understated and does not suggest a hard session.

## 5. Settings (FR-15.4, FR-15.8)

Stored in the existing `garmin-analytics-settings` table. Processing reads them at the start of a run.

| Setting | Default today | Recompute needed |
|---|---|---|
| HR zones: Garmin's (current) or custom boundaries | Garmin's | yes |
| Maximum and resting HR used for TRIMP | from Garmin zones | yes |
| Intensity thresholds (hard: % in Z4–Z5, min in Z5; easy: % below Z3) | 15 %, 10 min, 80 % | yes |
| Sport corrections (from the overrides) | none | that activity only |
| Records exclusions | none | no |

- **Saving a setting that needs a recompute** sends the existing `RecomputeRequested` event. The page shows "recompute running" until `PROCESSING/last_run` reports it finished. A full recompute re-processes all 2,200 activities from raw in several 15-minute continuation runs (it took that during P2).
- **Also on the page:** activities that failed validation (FR-3.3.3), the last sync and processing runs, and the terrain settings (read-only; they are Terraform values).
- **Not editable:** the sync schedule (Terraform), the TRIMP sex (decision 1 of P2).

## 6. Changes to AWS

| Change | Where |
|---|---|
| Processing reads `settings` and `pr-overrides` (GetItem/Query) | processing IAM policy, `pipeline.py`, `context.py` |
| Sport corrections applied in Stage A; an override change re-processes the activity (fingerprint includes the override) | `stage_a.py`, `pipeline.py` |
| Optional: one more best-effort duration (2 h) | `best_efforts.py` (needs a recompute) |
| Nothing new to deploy for records, recovery and recommendations | dashboard only |

Cost: no change (DynamoDB reads are within the free tier).

## 7. Decisions

1. **Records computed in the dashboard** (no new table). Agree?
2. **Overrides:** "exclude from records" only, or also **"correct the sport"** (needs a processing change and a re-process)? I suggest both.
3. **Elevation records from the terrain model** where available, Garmin otherwise?
4. **Max speed:** not stored, and GPS max speed is glitch-prone. Use the **best 1-minute speed** as the "top speed" record instead?
5. **Settings scope:** the table in §5. Anything to add or remove?
6. **Hiking repeated-trail records:** defer to v2?
7. **Recovery and recommendation rules** (§3, §4): acceptable as a starting point? The thresholds would be settings later.

## 8. Delivery steps

1. **P4.1 — Records and corrections. Done.** `views/records.py`, `dashboard_core/records_logic.py`; corrections are stored in `pr-overrides` under pk `OVERRIDES`, sk = activity id (one Query reads them all; the dashboard role has no Scan). The dashboard applies both kinds at once to Activities, Trends and Records; processing applies the sport correction to load and the Overview in P4.3.
2. **P4.2 — Recovery status and Recommendations. Done.** `views/recommendations.py`, `dashboard_core/recovery_logic.py`; a one-line summary on the Overview. Rules exactly as §3 and §4.
3. **P4.3 — Settings, sport corrections and recompute. Done: deployed, recompute run on 21 Dec 2026 (2,214 activities in 24 minutes, 0 failures) with your zones 100/140/146/154/163.**
   - **Why "my zones" was added:** the watch's recorded zone times put zone 4 at about 150 bpm, while Garmin Connect's profile zones start zone 4 at 176, and the owner rates up to 146 bpm as easy; almost every recent run came out hard. Settings now offer "My zones, from the heart-rate samples" (default floors 100/140/147/155/164, from an estimated lactate threshold of 164 bpm, Friel), for running and hiking or all sports. Activities without HR samples keep Garmin's figures. A helper fills the zones from a tested threshold HR.
   - Settings item: `garmin-analytics-settings`, pk `settings`, sk `v1`: `zone_mode`, `custom_floors`, `custom_sports`, `hr_max`, `hr_rest`, `hard_share_z45`, `hard_min_z5_s`, `easy_share_below_z3`. Read by processing (`settings.py`) at the start of each run; saving sends `RecomputeRequested` with `scope: all` (full recompute).
   - Sport corrections: processing reads `pr-overrides` and uses the corrected sport in Stage A. The correction is part of the activity's fingerprint, so changing one re-processes only that activity: the dashboard sends `RecomputeRequested` with `scope: changed`, routed by a new rule to a normal ("sync") run.
   - A full recompute rewrites every stream file, so the terrain step redoes all activities afterwards (about 7 minutes).
