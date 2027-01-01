# GPU Rig Monitoring Platform — Future Features (v3)

**Audited:** 2027-01-01 against `main` @ `66613a5` (agent schema 1.23)
**Revision 2 (2027-01-01):** §1 reworked — email only, per-user rule catalog set in Profile,
owner-scoped with no admin copies, alert state persisted in the database.
**Revision 3 (2027-01-01):** §1 — snapshot-only data sources spelled out, email reuses the
password-reset template path, per-user `User.language` for mail language, send failures
caught per recipient.
**Deployment assumption:** single self-hosted server, one operator account per rig set, cron-driven jobs (no Celery on `main`), agents strictly read-only.

This list is curated, not aspirational. Every item below either does not exist in the
codebase or exists only as unused data. Removed items are recorded at the bottom with
the reason, so the same ideas don't get re-proposed next quarter.

---

## 1. 🔔 Alerting & Notifications (email)
**Priority:** HIGH | **Complexity:** MEDIUM | **New app:** `alerts`
**Status:** ✅ DONE — implemented, merged to `main` 2027-01-01 (PR #265, `main` @ `f1d4d38`; post-merge verification in the plan, §15). Extension plan: §16 of the plan doc.
**Decisions:** email only (password-reset template path, send failures caught per recipient) · rules are a fixed catalog toggled **per user in Profile** · status rules ON by default · owner-scoped, **no admin copies** · one email per transition, no repeats and no acknowledge · mail rendered in the user's saved language

### Problem
The platform only displays data. A GPU at 95 °C, a disk at 98 %, a rig that vanished at
3 AM — nothing reaches the operator until someone opens the dashboard. This is the
largest remaining gap: data is collected 24/7 and never pushed.

### 1.0 How rig status actually works (checked on main @66613a5)
- **Heartbeat:** `metrics_app/serializers.py` sets `Rig.status = ONLINE` and inserts a
  `RigStatusEvent` only when the previous status differed from `online`.
- **Status cron:** `update_rig_status` (via `deploy/update_rig_status.sh`, cron `*/2`)
  moves ONLINE → **STALE** after 2 min without a heartbeat, and anything not yet
  OFFLINE → **OFFLINE** after 10 min. So the real "rig down" edge is
  **STALE → OFFLINE**; ONLINE → OFFLINE also happens directly if a cron run was missed.
  Rigs already OFFLINE are skipped, so there are no duplicate transitions.
- **`Rig.update_status()`** in `rigs/models.py` repeats the same 2/10-minute rule but has
  no callers — it is not part of the live flow and must not be used by alerts.
- **Consequence for rules:** alert on entering **OFFLINE** (≈10 min silence), not on
  STALE. STALE is the 2–10 min "missed a heartbeat" window that every reboot and every
  slow sample passes through; mailing on it would be noise. Recovery = the ingest
  heartbeat flipping the rig back to ONLINE, which also writes a status event.
- `check_alerts` reads `Rig.status` and does **not** re-derive timeouts, so 2 min / 10 min
  stay defined only in `update_rig_status`. Dependency to state in the docs: if that
  cron stops, no rig ever becomes OFFLINE and no offline mail fires.

### 1.1 Rules: catalog in code, user's selection in the database
A fixed catalog in `alerts/rules.py`, one typed evaluator per rule. The Profile page
renders the catalog as a checkbox + one threshold input per rule; the database stores
only the user's choices.

**Why a catalog and not a free-form rule builder:** every rule needs server-side
evaluation code against a known `LatestSnapshot` field, so an arbitrary metric name is
either invalid or needs defensive parsing for no benefit. The catalog keeps evaluation
typed and tested, removes the need for a rule CRUD page, and is exactly what the UI
needs: a checkbox and a number.

**Profile UI** (Accounts → Profile, next to Electricity rate):
- Per rule: checkbox **Enabled**, label + one-line description, threshold input with
  unit/min/max (only for numeric rules; hidden/disabled for `rig_offline`,
  `rig_recovered`).
- Recipient is shown read-only from `user.email` — it is the unique `USERNAME_FIELD`,
  required, so every account has one.
- Saving **upserts one `AlertRule` row per catalog rule** with the explicit
  `is_enabled`. That makes "I unchecked everything" a stored decision rather than the
  absence of rows. Rules a user has never saved fall back to the catalog default, so
  adding a rule later does not silently rewrite saved choices.
- Thresholds are validated server-side against the catalog min/max; out-of-range is a
  form error, never a silent clamp.
- Rules apply to **all rigs the user owns** in v1 (no per-rig/tag scope yet).

**Catalog v1**

| Rule key | Fires when | Subject | Default | Bounds | Default state | Duration | Clear condition |
|----------|-----------|---------|---------|--------|---------------|----------|-----------------|
| `rig_offline` | `Rig.status` becomes `offline` (stale→offline after 10 min silence) | rig | — | — | **ON** | — | status back to `online` |
| `rig_recovered` | rig returns `online` **while an offline alert was sent** | rig | — | — | **ON** | — | — |
| `gpu_temp` | `gpu_temps_json[i]` ≥ threshold | `gpu:<index>` | 85 °C | 50–110 | off | 5 min | below threshold − 5 °C |
| `cpu_temp` | `cpu_temp_c` ≥ threshold | rig | 85 °C | 50–110 | off | 5 min | below threshold − 5 °C |
| `storage_usage` | `storage_usage_pcts_json[i]` ≥ threshold | `disk:<device>` | 90 % | 50–100 | off | 5 min | below threshold − 5 pp |
| `memory_usage` | `mem_used_bytes / mem_total_bytes` ≥ threshold | rig | 95 % | 50–100 | off | 5 min | below threshold − 5 pp |

- GPU subjects are keyed by index (`gpu:0`), disks by `storage_devices_json` device name
  (stable across reboots; array index is not).
- Duration and hysteresis margin are part of the rule definition, not user input: one
  threshold field is enough to configure, and the margins are what stop flapping.
- **No SMART-health rule in v1:** `smart_health` is declared in the model and compacted,
  but the Linux agent only parses disk temperature from `smartctl -a` and always sends
  `smart_health: ''` (Windows sends `'unsupported'` on some disks). A health rule needs
  agent work first — see §4.
- **STALE is intentionally not selectable.**

**Data sources — `LatestSnapshot` only, never timeseries.** Every rule reads `Rig` (owner,
status) and `LatestSnapshot`, nothing else. `check_alerts` never queries `MetricSnapshot`,
`GPUMetric` or `StorageMetric` — those are the expensive tables the dashboard avoids for
display, and a 60 s cron must not scan them. Verified field locations:
`cpu_temp_c` exists on `LatestSnapshot` (it also exists on `MetricSnapshot` at
`metrics_app/models.py` L20 — use the snapshot copy, not that one);
`gpu_temps_json`, `storage_usage_pcts_json`, `storage_devices_json`, `mem_used_bytes`,
`mem_total_bytes` are all `LatestSnapshot` columns. Covered by a query-count test: one
`LatestSnapshot` query per evaluated user and no timeseries table in the query log.

### 1.2 Owner-scoped: no admin copies
- Rules belong to the rig owner; the recipient is `rig.owner.email`. A rule only ever
  evaluates the rigs that user owns.
- The admin flag (`User.is_admin`, given to the first user) grants **no** alert copy: no
  cross-user mail, no fleet-wide "any rig offline" rule, no digest to administrators.
  With hundreds of rigs that inbox is unreadable, and the admin dashboard is where fleet
  state is watched. An admin who also owns rigs gets alerts for those rigs only, as an
  owner.
- Users and rigs are already per-owner via `Rig.owner`; no new ownership model is needed.

### 1.3 A user with no rules checked is not evaluated at all
`check_alerts` builds the active rule set from catalog + `AlertRule` rows and drops users
with zero enabled rules **before** querying rigs or `LatestSnapshot`. Fully-disabled
users cost nothing and can never generate mail. There is no separate master switch —
"all unchecked" is the switch. Covered by a test that asserts zero `LatestSnapshot`
queries for a user with every rule disabled.

### 1.4 Rule status is stored in the database
**Yes — it has to be.** `check_alerts` runs as a short-lived management command every
~60 s, so the state machine must survive between runs and restarts; the chart cache
(55 s TTL, per process) is neither durable nor shared. Three tables:

```python
class AlertRule:    # user, rule_key, is_enabled, threshold (null for status rules), updated_at
                    # unique (user, rule_key)   — the user's choice

class AlertState:   # user, rule_key, rig (FK), subject ('', 'gpu:0', 'disk:/dev/sda'),
                    # state ('ok'|'pending'|'firing'), breach_since, fired_at,
                    # last_value, resolved_at, updated_at
                    # unique (user, rule_key, rig, subject)  — current state per subject

class AlertEvent:   # user, rule_key, rig, subject, event_type ('triggered'|'recovered'
                    # |'suppressed'), value, message, delivered (bool), attempts,
                    # error, created_at   — outbox + audit log; one row per transition
```

- **State is per subject, not per rule:** a hot GPU 0 must not mask GPU 1, and a full
  disk must not mask another disk. Rig-level rules use `subject = ''`. A rule's overall
  status for UI is derived (`any state == firing`).
- **States:** `ok → pending` (condition true, waiting out `duration`, `breach_since`
  recorded) `→ firing` (transition queued as an `AlertEvent`) `→ ok` (clear condition
  met).
  **No ACKNOWLEDGED** in v1: mail is sent once per episode and never repeated, so an
  acknowledge action would suppress nothing.
- **Recovery gating:** `rig_recovered` fires only if the offline trigger was actually
  delivered (`AlertEvent.delivered=True`). A 2-minute reboot that only reached STALE
  sends nothing, and therefore no "back online" mail either.
- **`AlertEvent` is the outbox:** a transition inserts `delivered=False`; the send pass
  marks it `delivered=True` on success, or increments `attempts`, stores `error` and
  leaves it for the next run. No second delivery column on the state row, no duplicate
  mail, and a future UI reads the same table.
- **Nothing heard, nothing resolved:** if a state clears before its `triggered` event
  was delivered, the undelivered event is deleted and no `recovered` event is created.
- **Concurrency:** one cron instance at a time (`flock`, same pattern as the agent
  wrapper); state writes and event inserts for a user happen in one transaction, the
  send pass runs after it. No overlapping run can double-send.
- **Cleanup:** rig delete cascades `AlertState`/`AlertEvent` (add the alert models to
  the explicit cleanup in `dashboard/views.py` `rig_delete`). If a subject disappears
  from the snapshot (GPU removed, disk unplugged), its state resolves to `ok` with no
  mail so removed hardware cannot stay `firing` forever.

### 1.5 Evaluation — `check_alerts` (cron every 60 s, `flock`)
1. Merge catalog + `AlertRule` rows → active rules per user; drop users with none (§1.3).
2. Per remaining user: `Rig.objects.filter(owner=user)` and one
   `LatestSnapshot.objects.filter(rig_uuid__in=...)` query. Metric rules skip rigs that
   are not `online` (the snapshot may be hours old).
3. Evaluate each rule to `(is_breaching, value, subject)`; a rule whose metric is
   `None` is not evaluated (`null` = unknown, never "below threshold").
4. Compare with the user's `AlertState` rows (one query), apply duration and hysteresis,
   write state changes.
5. **Batch per user per run:** collect all transitions for that user into one email
   (an 8-GPU rig with every GPU hot produces one mail with eight lines, not eight
   mails). Events are still recorded individually.
6. Write transitions as `AlertEvent` rows (`delivered=False`); send pass then renders
   one mail per user with all pending events and flips them to `delivered=True`.
7. Rigs in maintenance (§6): write `event_type='suppressed'`, do not fire, do not mail.

### 1.6 Email delivery — reuse the password-reset path
Password reset already proves the mechanism in this codebase: a Django template
(`accounts/password_reset_email.html` + `_subject.txt`), rendered through
`{% translate %}`/`{% blocktranslate %}`, sent by Django's mail backend using the
`EMAIL_*` environment settings (`settings.py` L225–241, SMTP when `EMAIL_HOST` is set).
Alerts use the same path:

- `templates/alerts/alert_email.txt` (+ `alert_email_subject.txt`) rendered with
  `render_to_string` and sent with `EmailMessage(...).send()` on the default connection —
  no new backend, no new dependency, no HTML build pipeline.
- **Two differences from the reset view, both handled below:** the reset view runs inside
  a request, so its active language comes from the request/cookie — `check_alerts` runs
  from cron with no request, so the language is set explicitly around rendering (§1.6b);
  and the reset view sends one mail per request event, while alerts send one batched mail
  per user per run (the body template loops over `events` in context).
- SMTP is assumed configured in production; the console fallback is a dev-side default,
  not a condition worth a UI warning. No "SMTP not configured" banner.
- **Every send is wrapped in its own `try/except`:**

  ```python
  try:
      EmailMessage(subject, body, settings.DEFAULT_FROM_EMAIL, [user.email]).send()
  except Exception as exc:          # SMTP error, malformed address, bad header
      AlertEvent.objects.create(..., delivered=False, error=str(exc)[:500])
      logger.exception("alert mail to user %s failed", user.pk)
  ```

  A weird address such as `ears@head.neck` fails at SMTP time (`BadHeaderError` /
  `SMTPRecipientsRefused` / `ValueError`); the command must not crash and must not stop
  the remaining users in the same run. One `try` per user send, never one around the
  whole batch. The failed event stays `delivered=False` and is retried next run.
- Subject `[GPU Rig] <rig name>: <rule> <value>`; body lists rig, rule, value vs
  threshold, trigger/clear, timestamp, and a link to the rig page.
- One mail per user per run listing every transition from that run — an 8-GPU rig with
  all GPUs hot produces one mail with 8 lines, not 8 mails.
- Password reset opens an SMTP connection per mail; at alert volume that is fine. Reuse
  one `get_connection()` for the run only if the user count ever makes it worth it.

**1.6b Mail language — persist the user's last picked language.**
- Add `User.language = CharField(max_length=8, choices=settings.LANGUAGES, blank=True,
  default='')`; `''` = never picked, falls back to `settings.LANGUAGE_CODE`. `LANGUAGES`
  already defines en/pl/de/ru.
- The nav selector already POSTs to Django's `set_language` (`/i18n/`), which sets the
  `django_language` cookie for a year (`LANGUAGE_COOKIE_AGE`). No form or URL change.
- Persist it with a small middleware placed after `LocaleMiddleware` and
  `AuthenticationMiddleware`: for authenticated requests, when the language cookie is
  present and differs from `user.language` (and is a valid `LANGUAGES` code), save the
  field. This catches every switch without touching the selector template, and also
  captures the cookie that existing users already have — no data migration needed.
  Optional nicety: when no cookie exists but `user.language` is set, set the cookie on
  that response so the account's language follows across devices.
- Render subject + body inside
  `with translation.override(user.language or settings.LANGUAGE_CODE):` — the templates
  use `{% translate %}`/`{% blocktranslate %}`, so gettext picks it up.
- Alert template strings are added to `i18n/ui_strings.tsv` and the catalogs rebuilt with
  `python3 scripts/i18n_build_po.py && python3 scripts/i18n_catalog.py check && python3 scripts/i18n_catalog.py compile`
  (see `docs/I18N.md`); strings in templates are extracted the same way as the reset mail.
- Fallback for users who never picked a language is `en` today.

- Email-only by decision: no Slack/Telegram/ntfy/webhook adapters, no channel field on
  the rule. A later channel is a new sender beside this one, not a schema redesign.

### 1.7 Edge cases
- **No sensor / missing field** (`cpu_temp_c` null on some boards): skip the rule for
  that sample, don't fire and don't clear an existing state.
- **Offline rig with an old snapshot:** metric rules don't run; the rig is already
  `offline`, so only status rules apply. A firing temperature alert on a rig that went
  offline stays firing until it reports again, or resolves via subject cleanup.
- **Same rule, several rigs:** independent `AlertState` per rig.
- **Threshold out of bounds / non-numeric input:** Profile form error, no save.
- **Simultaneous runs:** `flock` keeps a single instance; an event becomes
  `delivered=True` only after a successful send, so a retry cannot duplicate mail.
- **Rule removed from the catalog in a later release:** its rows are ignored by
  evaluation; add a data migration to delete them and a catalog check so no orphan key
  ships.
- **Fleet scale:** queries are per user and per rig-set, no per-rule queries; at 100s of
  rigs this is a handful of queries per run.
- **Malformed / undeliverable address:** send is wrapped per user; failure is recorded on
  `AlertEvent(delivered=False, error=...)`, the rest of the run continues, and the send is
  retried next run. The cron command never crashes on mail errors.
- **Language changed between runs:** the next mail uses the new `User.language`; nothing
  is stored per event, so there is no stale-language state to migrate.
- **Tests to write:** duration→firing, hysteresis clear, recovery gating (STALE round
  trip sends nothing), offline→online pair, send-failure retry, no duplicate mail on
  re-run, disabled user issues zero snapshot queries, subject removal auto-clears,
  admin receives nothing for other users' rigs, threshold bounds validation, a bad
  recipient address does not stop other users in the run, mail rendered in the user's
  `language` (e.g. `pl`), middleware persists cookie→`User.language`, and the command's
  query log contains no `metrics_metricsnapshot` / `metrics_gpumetric` /
  `metrics_storagemetric` reads.

### 1.8 Out of scope for v1
Email only · no admin/fleet copies · no per-rig or per-tag rule scope · no repeat
reminders, acknowledge, quiet hours (the 3 AM rig-down mail is the point) · no
SMART-health rule until the agent sends `smart_health` · no custom/free-form metrics ·
no cost/idle alerts (those need aggregate evaluators, §5/§7).

### 1.9 In-app alert bell (implemented 2027-01-01)
Mail is sent on the first occurrence of a transition, so a firing alert is otherwise
only visible in the inbox. The dashboard surfaces it too:

- **Bell icon in the nav bar** (authenticated users only). It **flashes** while the user
  has unseen alert events and shows a badge with the unseen count.
- **New events** = this user's `AlertEvent` rows with `seen_at IS NULL` (any event type,
  delivered or still pending; an undelivered trigger that was cancelled is deleted by
  `check_alerts` and therefore never appears).
- **Click → dropdown** listing those events: rig name, wording ("Rig offline",
  "Rig back online", "GPU temperature" …), subject (GPU 0 / disk /dev/sda),
  value/threshold, timestamp — the same facts as the mail line.
- **Clear**: marks all the user's unseen events as seen (`seen_at = now`) and stops the
  flashing/badge. Rows are never deleted (the table stays the audit log); clearing only
  means "I have seen these on the dashboard" — it does not silence alerts and it does
  **not** re-arm them. There is deliberately no manual re-arm/ack button: it would let
  a user re-mail the same unfixed problem on demand and exhaust the SMTP quota; a rule
  only re-arms when the condition itself clears (value below threshold − margin, or rig
  online again) and then breaches again for the rule's duration (5 min for metric
  rules).
- **Explained in Profile**: the Alert Notifications section carries a short "How alerts
  work" box stating the email-per-trigger-and-clear rule, the 5-minute sustain, what
  dashboard Clear does, the no-re-arm-button rule and the clear margin (threshold − 5).
- **Per-user scope**: only events of the user's own rigs; admin gets exactly the same
  as for mail — nothing extra.
- **HTMX**: bell is a partial polled with `hx-get` + `hx-trigger="every 60s"` and
  `hx-swap="innerHTML"`; flashing is a Tailwind CDN animation (`animate-pulse`) applied
  only when count > 0, so a quiet dashboard does not move — no custom CSS (project rule).
- **Model**: add `AlertEvent.seen_at` (nullable DateTimeField) + index `(user, seen_at)`
  — migration `alerts/0002`, no new table. Existing events start unseen (backfill null).
- **Register/urls**: `alerts/views.py` (`alert_bell`, `clear_alerts` POST),
  `alerts/urls.py` included from the root `urls.py`; `base.html` includes the partial in
  the header (desktop + mobile).
- **Tests**: badge counts only this user's unseen events; clear only touches own rows;
  clear is idempotent; bell partial renders the flashing class only when count > 0;
  other users'/admin's events never counted; polling URL requires login.

### Implementation steps
> File-level plan with commits, tests and deploy steps:
> `docs/future_plans/ALERTING_NOTIFICATIONS_PLAN.md`.

1. `alerts/rules.py` — catalog, evaluators, and a Django system check (every key has an
   evaluator, defaults inside bounds, clear threshold below trigger).
2. Models + migration + admin registration; `User.language` field + cookie→user sync
   middleware (settings `MIDDLEWARE`), language selector untouched.
3. Profile "Alerts" section (checkbox + threshold, validation); mail templates
   (`alerts/alert_email.txt`, subject); all new strings into `i18n/ui_strings.tsv` for
   en/pl/de/ru and catalogs rebuilt.
4. `check_alerts` management command (snapshot-only reads, batched mail per user,
   `translation.override`), `flock` cron wrapper + `/etc/cron.d` entry, documented in
   `docs/DEPLOYMENT_GUIDE.md` and Architecture §4.7.
5. Tests listed in §1.7.
6. §1.9 bell: nav bell with unseen events + Clear action (implemented as follow-up).
7. Docs + skill update, per the repo's defense rule.

### Why first
It turns a dashboard into a monitoring system, and the state tables it introduces are
what §6 (maintenance suppression) and any later digest read from.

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
- **SMART health history:** moved to Phase B — `StorageMetric.smart_health` exists in the
  model and is compacted, but neither agent populates it today: the Linux agent parses
  only temperature from `smartctl -a` and sends `smart_health: ''`, the Windows agent
  sends `'unsupported'` on some disks. `''`/`'unsupported'` must not be read as "failed".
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
- Disk health and wear: populate `smart_health` from the SMART overall-health
  assessment line, plus NVMe `percentage_used`, media errors, unsafe shutdowns,
  reallocated sectors — `smartctl -a`/`nvme smart-log` already runs in both agents, but
  today only disk temperature is extracted.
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
| 1 | §1 Alerting & Notifications (email, per-user rules) | 2–3 days | Highest value; state tables feed §6 and any digest |
| 2 | §6 Maintenance Mode | 0.5 day | Small; completes alerting story (no false alarms) |
| 3 | §2 Availability History | 1–2 days | Pure server-side, data already collected |
| 4 | §3 Multi-Rig Comparison | 1–2 days | Fleet owners' daily question; reuses chart queries |
| 5 | §4 Hardware Health (Phase A) | 1–2 days | Uses existing serial/WWN/PCIe data; SMART health needs agent work |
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