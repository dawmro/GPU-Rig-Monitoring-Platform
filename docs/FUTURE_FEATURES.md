# GPU Rig Monitoring Platform — Future Features (v3)

**Audited:** 2027-01-01 against `main` @ `66613a5` (agent schema 1.23)
**Deployment assumption:** single self-hosted server, one operator account per rig set, cron-driven jobs (no Celery on `main`), agents strictly read-only.

This list is curated, not aspirational. Every item below either does not exist in the
codebase or exists only as unused data. Removed items are recorded at the bottom with
the reason, so the same ideas don't get re-proposed next quarter.

---

## 1. 🔔 Alerting & Notifications
**Priority:** HIGH | **Complexity:** MEDIUM | **New app:** `alerts`
**Status:** NOT STARTED

### Problem
The platform only *displays*. An overheated GPU, a dead disk, a rig that vanished at
3 AM — nothing tells the operator until someone opens the dashboard. For a monitoring
tool this is the biggest remaining gap: data is collected 24/7 but never pushed.

### Scope
- **Metric rules:** pick a metric already stored (`gpu_temp_c`, `gpu_util_pct`,
  `storage_usage_pct`, `cpu_temp_c`, `mem_used_bytes`, `power_total_w`,
  `storage_smart_health`, or the new daily cost/availability values), a comparison
  (`>`, `<`, `>=`, `<=`, `=`), a threshold, and a scope (`all`, a tag, one rig, or a
  single GPU index).
- **Status rules:** fire on `online → stale`, `online → offline`, `* → online`
  (recovered). Stale/offline thresholds stay in `update_rig_status` (2 / 10 min) —
  don't duplicate them in alert config.
- **State machine with hysteresis:** `OK → PENDING (duration) → FIRING → ACKNOWLEDGED
  → OK`. Trigger and clear thresholds are separate so fan cycling at 85 °C doesn't
  flap. `duration_s` filters one-sample spikes; `cooldown_s` limits repeat sends.
- **Channels:** email (SMTP already in `settings.py`), `ntfy` (single HTTP POST, works
  on phones without a bot), Discord/Slack incoming webhook, and one generic JSON
  webhook. All adapters share one `send(event)` interface and log failures instead of
  dropping the event.
- **Delivery log:** every attempt stored (channel, HTTP status, error) so "why didn't
  I get the alert" is answerable.
- **UI:** bell in `base.html` nav with unacknowledged count; alert history page with
  filters (severity, rig, metric, range) and Acknowledge; rules CRUD table with
  pause/resume and last-triggered.
- **Evaluation:** management command `check_alerts` on a 60 s cron, reading
  `LatestSnapshot` per active rule (never scanning timeseries). Batching not needed at
  this fleet size, but keep the loop per-rig so it doesn't grow a query per rule.
- **Quiet hours / maintenance:** per-rule `quiet_hours` optional; maintenance mode
  (§6) suppresses firing and marks the event as suppressed rather than resolving it.

### Data model (sketch)
```python
class AlertRule:      # user, name, metric|status_rule, condition, threshold, clear_threshold,
                      # duration_s, cooldown_s, severity, scope(kind,key), channels,
                      # quiet_hours_json, is_active, last_triggered_at
class AlertEvent:     # rule, rig, state, metric_value, message, triggered_at,
                      # acknowledged_at, resolved_at
class AlertDelivery:  # event, channel, ok, status_code, error, sent_at
```

### Edge cases
- Rule deleted mid-episode → cascade events, keep delivery log rows.
- Metric missing/null in `LatestSnapshot` (e.g. `cpu_temp_c` on a rig without the
  sensor) must not fire `< threshold` rules. Treat null as "no data".
- One rig, two rules on the same metric (85 warning / 95 critical) are independent.
- Scope by tag must re-evaluate when tags change; store tag name, not ids, or resolve
  at evaluation time.
- Agent offline means no fresh values: only status rules should fire, not "GPU temp
  < 5 °C" from stale data. Skip metric rules for non-ONLINE rigs.

### Why first
It converts a dashboard into a monitoring system. Everything else in this list is
cheaper to trust once alerts exist.

---

## 2. ⏱ Availability History & Downtime Log
**Priority:** HIGH | **Complexity:** LOW–MEDIUM | **Enhancement:** `dashboard`
**Status:** NOT STARTED — data already exists

### Problem
`RigStatusEvent` (migration `0006`) records every status transition and its docstring
promises "historical availability charts and downtime analysis", but nothing reads it.
Operators currently cannot answer "was this rig up 99% of last week?" or "how long was
it down on Tuesday?".

Note: the existing **Uptime** chart in Historical Charts plots OS uptime seconds
(`MetricSnapshot.uptime_s`, reset on reboot). It is not availability — keep the naming
distinct ("Availability", "Downtime").

### Scope
- Derive intervals from `RigStatusEvent` transitions: `online` = up, `stale`/`offline`
  = down; interval ends at next event or `now`.
- Per-rig availability % for 24 h / 7 d / 30 d, plus total downtime duration.
- **Downtime log table:** start, end, duration, entry status, exit status — newest
  first, with the rig's last `latest_errors_json` snapshot at downtime start for context.
- **Fleet availability card** on Fleet Overview: worst rigs, total downtime today.
- Reuse the range toggle pattern and HTMX partials from the Report tab; compute in SQL
  (`lag()` over `timestamp` per `rig_uuid`, or a Python pass over a bounded event list).
- Retention: `RigStatusEvent` has no cleanup command today. Add one (e.g. 90 days) as
  part of this item, otherwise the table grows forever.

### Edge cases
- Missing transitions: a rig that is offline and then never returns has an open
  interval — availability must be computed against `min(now, range_end)`, not dropped.
- Heartbeat every 60 s creates no event when status stays `online`, so intervals stay
  coarse and cheap.
- Rig deleted → events are keyed by `rig_uuid` (no FK), so clean them up explicitly in
  `rig_delete`, which currently deletes related timeseries rows.
- Server restart / cron gap longer than 10 min can invent a fake downtime block if
  `update_rig_status` didn't run. Mark gaps caused by missing status-check runs as
  unknown, not down, if the last event is older than the cron interval.

---

## 3. 📊 Multi-Rig Comparison & Fleet Trends
**Priority:** MEDIUM–HIGH | **Complexity:** MEDIUM | **Enhancement:** `dashboard` + `metrics_app`

### Problem
Charts are one rig at a time. A 4-rig owner opens four tabs to answer "which rig runs
hotter / draws more / idles more?", and there is no fleet-level trend line at all
(Fleet Overview is a snapshot table, not a time series).

### Scope
- **Compare page** (`/dashboard/compare/`): pick 2–5 rigs, metric, range; overlay
  lines with a fixed palette; legend shows `rig name (GPU model)`.
- **Fleet aggregate line**: mean and max across all (or tagged) rigs on the same chart,
  computed in SQL over compacted buckets — no per-row Python.
- **Normalized view** for mixed GPU models: absolute and per-GPU-average modes, since
  a 4-GPU rig and an 8-GPU rig are not comparable by total power.
- Reuse the existing chart-data endpoint shape; add `?rig_uuids=a,b,c` or a new
  endpoint, whichever keeps `ChartDataView` throttle/caching intact.

### Explicitly cut from the old version
The old draft also proposed a new "Fleet Dashboard Widget" with summary cards and
top-5 hottest rigs. That duplicates Fleet Overview (§5.2), which already shows temp,
util, power, disk and agent columns per rig. Only the time-series comparison is new.

### Edge cases
- Rigs with different ranges: missing buckets must render as gaps, not zero.
- 30 d range × 5 rigs on 1 h buckets is fine; 24 h × 5 rigs at 1 min is ~7k points per
  series — cap points by using the existing compaction queries, not raw rows.
- Rig renamed mid-range → title uses current name, note is unnecessary.
- Per-GPU-only metrics (temp/util/power) need a rig-level rollup definition
  (mean for temp/util, sum for power) — state it in the UI, not just the code.

---

## 4. 🩺 Hardware Health & Change Detection
**Priority:** MEDIUM | **Complexity:** MEDIUM (Phase A) / MEDIUM–HIGH (Phase B)
**Enhancement:** `dashboard` + agent schema bump

### Problem
The platform shows current readings but not degradation or physical changes. Real
failures show up as: disk SMART health flipping to failing, NVMe wear climbing, PCIe
link dropping from Gen4 x16 to Gen1 x1 (riser/board problem), a GPU swapped or a disk
replaced, thermal throttling. Only the raw values are visible, and only right now.

### Phase A — server-side, no agent change
- **SMART health history:** `StorageMetric.smart_health` is stored per sample but only
  shown as a current value; show transitions (`PASSED → FAILED`) as events and a
  per-disk timeline.
- **PCIe link degradation:** `LatestSnapshot.gpu_pcie_gen_json` holds current gen per
  GPU. Compare against the GPU's max supported gen (new static field, or the max ever
  observed for that GPU model) and flag downgrades with a "degraded since" timestamp.
- **Identity change detection:** on ingest, compare `gpu_serials_json`,
  `gpu_board_part_numbers_json`, `gpu_vbios_json`, `storage_serials_json`,
  `storage_wwns_json`, and GPU count against the previous snapshot. Emit a
  hardware-change event ("disk sda serial changed", "GPU 1 serial replaced") — this is
  the one signal operators currently get only by reading numbers themselves.
- **Health badge** per rig in Fleet Overview derived from these events (ok / warning /
  critical), plus a "Hardware changes" list on the rig detail page.

### Phase B — needs agent collection (schema bump)
- GPU throttle reasons (`nvmlDeviceGetCurrentClocksThrottleReasons`), power/thermal
  brake counters, ECC error counts, retired pages, Xid/Xid-critical errors from
  `dmesg`/Event Log.
- NVMe `percentage_used`, media errors, unsafe shutdowns, reallocated sectors —
  `smartctl -a`/`nvme smart-log` already runs in the agent, but only temp/health are
  extracted today.
- Schema bump rules apply: whitelist keys + bump `__schema_version__` in both agents
  and server in the same commit; add `static_fields` and `agg_fields` entries for any
  new numeric field; add a backfill-coverage check.

### Edge cases
- Agents that don't report a field (old version, virtual disk, consumer SATA) → null
  means unknown, never "degraded".
- VM rigs have no real SMART/PCIe data; suppress health badges for rigs with a
  virtualized GPU/disk rather than showing permanent warnings.
- Serial churn on Windows virtual disks / USB enclosures can produce false "disk
  changed" events — require the change to persist for 2 consecutive heartbeats.
- Keep the transition logic in the ingest path cheap: comparisons only, no queries.

---

## 5. 💸 Idle GPU & Wasted-Cost Analysis
**Priority:** MEDIUM | **Complexity:** MEDIUM | **Enhancement:** `metrics_app` + `dashboard`

### Problem
Owners pay for power and (often) rent hardware; idle GPUs are the largest waste and
are invisible. No card answers "how many GPU-hours were idle this week and what did
that cost me?" The data needed is already there: `GPUMetric.utilization_pct` and
`power_draw_w`, per-minute and then compacted.

### Scope
- Define idle as utilization below a threshold (default 5%) with power above a floor
  (default 20% of the GPU's limit) for at least N consecutive minutes (default 15) —
  both configurable per user, with sane defaults.
- Per-rig / per-GPU: idle GPU-hours, idle share of total GPU-hours, and **idle cost**
  = idle GPU-hours × that GPU's average draw × `user.electricity_rate_kwh`.
- Breakdown card in the Report tab ("Idle time & cost") and a fleet table ("top idle
  rigs this week").
- Weekly digest (see §7) includes idle cost — it's the number owners act on.

### Edge cases
- Rigs with no GPU telemetry (driver down, `nvidia-smi` missing) → excluded, not idle.
- Idle definition must not count a rig that is offline; skip `stale`/`offline` periods
  using `RigStatusEvent` intervals.
- GPU indexed differently across samples (fewer GPUs after a failure) — key by index,
  don't join on count.
- Thresholds are user settings, so compute from stored power/util, not from precomputed
  flags, to keep history re-computable when defaults change.
- Cost uses average draw during the idle window, not the GPU's TDP.

---

## 6. 🛠 Maintenance Mode & Planned Downtime
**Priority:** MEDIUM | **Complexity:** LOW | **Enhancement:** `rigs` + `dashboard`
**Status:** NOT STARTED — depends on §1 for suppression, useful on its own for UI

### Problem
Reboots, GPU swaps and cable work look exactly like failures: rig goes stale/offline,
alerts fire, availability takes a hit, and the operator learns to ignore alerts.

### Scope
- `Rig.maintenance_until` (nullable) + optional note; set from the rig detail page
  ("Maintenance for 2h / until date").
- While active: status badge shows `MAINTENANCE` (distinct from `OFFLINE`), Fleet
  Overview filters/shows it, alert evaluation suppresses firing for that rig and logs
  the skip, availability excludes the window as planned downtime (not counted as up or
  as an SLA breach).
- Auto-expire when `maintenance_until` passes; no cron needed — evaluate on read.
- Audit log entries for start/end (`audit` app already logs user actions).

### Edge cases
- Maintenance overruns: auto-expire silently returns the rig to the normal state; if it
  is still offline the alert fires then (correct behaviour, but say so in the UI).
- A rig in maintenance still receives heartbeats and data — ingest must not clear the
  flag (`update_rig_status` sets status; maintenance is a separate overlay field and
  must never be overwritten by the status machine).
- Fleet-level rule and per-rig rule both silenced; the event is recorded as
  `suppressed` so history explains the gap.

---

## 7. 📧 Reports, Weekly Digest & CSV Export
**Priority:** MEDIUM | **Complexity:** MEDIUM | **Enhancement:** `dashboard` (`reports` only if it grows)
**Status:** NOT STARTED

### Problem
The Report tab answers questions on screen, but owners need data outside the browser:
accounting wants CSV, and nobody wants to remember to check a tab weekly. There is no
export endpoint anywhere in the project today (`grep` for csv/export returns nothing).

### Scope (in this order)
1. **CSV export** — Report tab and chart data as CSV, honoring the selected range and
   rig; streamed response, same rate limiting as the report endpoint. This is the
   cheap, high-utility piece.
2. **Scheduled HTML digest** — daily or weekly email over existing SMTP: fleet totals
   (rigs online/offline, downtime, avg/max temp, energy kWh, cost), top errors, worst
   rigs, idle cost (§5), unacknowledged alerts. Inline HTML only, no attachment
   pipeline.
3. **Per-rule/opt-in subscriptions** (who receives, which day/hour) stored in a small
   model; cron command `send_digest` daily at 09:00 server time.
4. PDF export — only if requested after 1–3 ship. No PDF library exists in the
   project yet, and HTML digest + CSV covers the accounting use case.

### Edge cases
- Empty period → send "no data" digest only if it is a scheduled digest (silence would
  look like a broken job); for manual CSV, return a header-only file.
- Don't email secrets: no API keys, no SMTP details in the digest.
- Large CSV (30 d × many GPUs) → streaming `StreamingHttpResponse`, not a list in memory.
- Follow the energy/cost math already used in the Report tab (`sum(avg_power × bucket_hours) / 1000`),
  don't re-derive it differently.
- Timezone: server time, state it in the email footer.

---

## 8. 💵 Vast.ai Profitability (Earnings vs Measured Cost)
**Priority:** MEDIUM | **Complexity:** MEDIUM | **Enhancement:** `vast_ai` + `rigs`
**Status:** NOT STARTED

### Problem
The Vast.ai report shows account earnings and invoices; the rig side measures power
cost. Neither answers the actual question for a renter: **is this machine making money
after electricity?** Both data sets already exist.

### Scope
- Link a rig to a Vast machine: `Rig.vast_machine_id` (nullable, set from rig detail
  or Vast.ai page), since `per_machine` earnings rows carry `machine_id` and rig names
  do not match reliably.
- Per-machine profitability for 24 h / 7 d / 30 d: gross earnings (existing reporting
  math, `sla_earn` kept separate as today) − electricity cost (rig's measured kWh ×
  rate) = net; per-day series and a fleet total.
- Show "unlinked machines" explicitly instead of guessing the mapping.
- Card on the Vast.ai report page and the rig detail page; reuse the existing
  earnings-index builder in `vast_ai/services/reporting.py`.

### Edge cases
- Machine rented but rig offline → earnings with no cost data: show "cost unknown",
  don't count as 100% profit.
- Vast.ai earnings are account-level USD; cost is in the user's currency setting today
  (only `electricity_rate_kwh` exists) — state the currency and don't convert silently.
- Only some rigs are on Vast.ai: fleet totals must separate rented vs local rigs.
- The Vast.ai connection is per-user and encrypted; profit page must respect the same
  connection resolution and admin-view paths as the existing report.

---

## 9. 🔐 Two-Factor Authentication (2FA)
**Priority:** MEDIUM | **Complexity:** LOW | **Enhancement:** `accounts`
**Status:** NOT STARTED

### Problem
A single password protects rig names, locations, API keys and the ability to delete
rigs and their history. Staff accounts have even more reach.

### Scope
- TOTP (`pyotp`, pure Python) with QR setup, confirmation step, 10 single-use backup
  codes (hashed, not plaintext), login challenge after password, optional forced 2FA
  for staff via a setting.
- API key auth (`X-API-Key` + HMAC path, `accounts/authentication.py`) is untouched —
  agents don't speak TOTP and must keep working.
- Disable 2FA from Django admin for recovery.

### Edge cases
- Invalidating existing sessions on enable (re-login required) and on backup-code use.
- TOTP depends on server clock — state NTP as a prerequisite in the deployment guide.
- Backup codes consumed on use; regenerate invalidates the old set.

---

## 10. 🌐 Public Status Page
**Priority:** LOW | **Complexity:** LOW | **New app:** `statuspage` (or a view + model in `dashboard`)
**Status:** NOT STARTED — trimmed from the old draft

### Problem
Sharing "is my farm up?" with a client or colleague currently means handing over
login credentials.

### Scope (trimmed)
- One page per user at an unguessable slug (`/status/<12-char>/`), no auth, read-only:
  fleet summary, per-rig status badge and last seen; optional GPU temp/power and
  optional anonymized rig names.
- Owner controls: enable/disable, regenerate slug, toggle metrics/names. No theme
  picker, no custom HTML, no iframe-specific view in v1 — those were cosmetic bloat.
- Rate limit per IP; no historical charts, no errors, no UUIDs on the page.
- Only `LatestSnapshot`-level data, so it stays cheap under polling.

### Edge cases
- All rigs offline → explicit banner, not a blank table.
- Slug leaked → regenerate invalidates immediately; old URL returns 404.
- User with zero rigs → "nothing to show" state.
- Never expose rig UUIDs, IPs, tags, or error text on the public page.

---

## Implementation conventions (apply to every item above)
These are the rules the codebase already enforces; a plan that skips them breaks
existing checks.

- **i18n:** every new UI string goes into `i18n/ui_strings.tsv` (source of truth) and
  all four locales (en/pl/de/ru). Nav entries, badges and alert messages included.
- **New numeric metric fields** need a `static_fields` entry when display-only and an
  `agg_fields` entry when charted (`avg_int` = `CAST(ROUND(AVG(f)) AS INTEGER)` for int
  columns). Missing entries silently drop data from tier-2/3 compaction.
- **Schema changes:** bump `__schema_version__` in both agents and server in the same
  commit; whitelist the new keys; add backfill columns and the coverage check.
- **HTMX partials:** poll with `hx-swap="innerHTML"`, never `outerHTML`; invalidate the
  rig cache (`invalidate_rig_cache`) after any write that changes displayed values.
- **Tests + check defense:** each item ships tests and a Django system check for its
  failure class (e.g. alert rule metric validity, status-event interval sanity, CSV
  rate limits), plus the doc/skill update.
- **No inline imports**, no local-time formatting without timezone awareness, no new
  aggregate in Python when SQL over compacted buckets works.

---

## Recommended order

| Order | Feature | Effort | Reason |
|-------|---------|--------|--------|
| 1 | §1 Alerting & Notifications | 2–3 days | Highest value; every later feature plugs into it |
| 2 | §6 Maintenance Mode | 0.5 day | Small; completes alerting story (no false alarms) |
| 3 | §2 Availability History | 1–2 days | Pure server-side, data already collected |
| 4 | §3 Multi-Rig Comparison | 1–2 days | Fleet owners' daily question; reuses chart queries |
| 5 | §4 Hardware Health (Phase A) | 1–2 days | Uses existing serial/WWN/PCIe/SMART data |
| 6 | §5 Idle GPU & Wasted Cost | 1–2 days | Actionable money number; feeds digest |
| 7 | §7 CSV Export + Digest | 1–2 days | Closes the "get data out" gap |
| 8 | §8 Vast.ai Profitability | 1–2 days | Unique to this deployment; needs rig↔machine link |
| 9 | §9 2FA | 0.5 day | Cheap security win |
| 10 | §10 Public Status Page | 1 day | Nice-to-have sharing |

---

## Removed from this document (and why)

| Old # | Feature | Verdict | Reason |
|-------|---------|---------|--------|
| 3 | Power Consumption & Cost Estimation | ✅ implemented | Agent collects power, `LatestSnapshot.power_*_w`, charts, fleet column, `electricity_rate_kwh` |
| 3b | Report Tab | ✅ implemented | Per-GPU/disk/network breakdown, kWh, cost estimate, 24h/7d/30d |
| 4 | Agent Auto-Update System | ❌ removed | Both agents already ship `check_update.py`; Fleet Overview already shows `agent_version`. Server-side canary/rollout control is fleet-SaaS machinery; unattended self-update of a privileged agent on a handful of rigs adds risk without benefit. Manual update per rig stays supported. |
| 5 | Custom Dashboards & Widget Layout | ❌ removed | Drag-and-drop widget grids + sharing assume a multi-user org. This is a single-operator tool with a layout tuned to the data; complexity (HIGH) far exceeds value. |
| 8 | Plugin System for Custom Metrics | ❌ removed | Would execute user-supplied Python inside a privileged, hardware-access agent. Fixed opt-in collectors are the safe way to add metrics; arbitrary code execution is not. |
| 9 | Multi-Tenancy & Team Management | ❌ removed | Contradicts the v1 non-goals (single self-hosted VPS, no distributed deployment). Adds an FK to every model/view for a deployment shape this platform doesn't have. |

**Not planned (unchanged non-goals):** full log aggregation, remote command
execution/remote terminal, public write API, Kubernetes/distributed deployment.

---

## Already implemented (kept out of the list above)

- Audit Log & Activity Feed, API key management (create/revoke/reactivate/delete/transfer)
- Log rotation + `app.log`-unwritable fallback (check E101)
- Mobile UX, tag-based rig grouping, chart & report caching (55 s TTL, invalidated on ingest)
- Power consumption (agent GPU/CPU/other + PSU efficiency, cost estimate)
- PCIe link monitoring + PCIe TX/RX throughput charts (schema 1.23, backfill check E100)
- Report tab (per-GPU/disk/network, energy kWh, cost)
- Container history (1000 unique states, dedup)
- GPU memory-controller utilization
- Vast.ai integration (connection, earnings chart/table, invoices, admin user switching)
- i18n (en/pl/de/ru, `i18n/ui_strings.tsv`)
- Agent version visibility in Fleet Overview; `check_update.py` in both agents