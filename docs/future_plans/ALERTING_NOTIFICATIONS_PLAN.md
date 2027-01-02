# Alerting & Notifications — Implementation Plan

**Branch:** `feat/alerting-notifications` — **merged to `main`** via PR #265 (merge `5f10af9`; `main` @ `f1d4d38`)
**Status:** ✅ **DONE** — implemented, merged and verified on `main` 2027-01-01 (post-merge status: §15).
Extension planning for the next phase: **§16**.
**Spec:** `docs/FUTURE_FEATURES.md` §1 (revision 3)
**Scope:** per-user email alerts evaluated by a 60 s management command against
`LatestSnapshot` only; fixed rule catalog toggled in Profile; alert state persisted in
the database; mail rendered via the same template path as password reset, in the user's
saved language.

---

## 0. Decisions locked in

| # | Decision | Choice |
|---|----------|--------|
| 1 | Channels | Email only. No Slack/Telegram/webhook, no channel field. |
| 2 | Rule source | Fixed catalog in code; user's enable flag + threshold in `AlertRule` rows. |
| 3 | Defaults | `rig_offline` and `rig_recovered` ON for users who never saved; all metric rules OFF. |
| 4 | Status edge | Entering `offline` (stale→offline, 10 min silence). `stale` is never an alert. |
| 5 | Recipients | `rig.owner.email` only. No admin copies, no fleet-wide alerts. |
| 6 | Repeat policy | One mail per transition; no repeats while firing, no acknowledge, no quiet hours. |
| 7 | Read source | `Rig` + `LatestSnapshot` only; never `MetricSnapshot` / `GPUMetric` / `StorageMetric`. |
| 8 | State | Persisted in `AlertState` per `(user, rule, rig, subject)`; `AlertEvent` is outbox + history. |
| 9 | Send failure | Catch per recipient, record on the event, retry next run, continue the batch. |
| 10 | Language | New `User.language`; mail rendered inside `translation.override(...)`. |
| 11 | Mail URL | New `SITE_URL` env setting; if empty, mail omits the rig link (no guessed host). |
| 12 | Re-arm | No manual re-arm endpoint/button (would let a user re-mail an unfixed problem on demand and exhaust SMTP). A rule re-arms only when the condition clears, then breaches for `duration_s` again. Every metric rule sustains 10 min. |

**Mail wording:** a status episode's recovery mail reads **"Rig back online"** (not
"Rig offline: Cleared"); status rules carry no Alert/Cleared suffix at all. Metric rules
keep `Rule: Alert` / `Rule: Cleared`.
**In-app bell (follow-up):** implemented on the same branch, see §14.

---

## 1. Verified current state (`main` @ `66613a5`)

| Fact | Evidence |
|------|----------|
| Heartbeat sets ONLINE + writes `RigStatusEvent` on change | `metrics_app/serializers.py` L809–818, L898 |
| Status cron: 2 min → stale, 10 min → offline | `rigs/management/commands/update_rig_status.py`; cron `*/2` in `DEPLOYMENT_GUIDE.md` L749; wrapper `deploy/update_rig_status.sh` |
| `Rig.update_status()` duplicates 2/10 min with no callers | `rigs/models.py` — dead path, not used by alerts |
| `Rig.owner` FK exists | `rigs/models.py` |
| Snapshot fields used by catalog | `LatestSnapshot` L324 `cpu_temp_c`, L343/348 mem, L383 `gpu_temps_json`, L405 `storage_devices_json`, L409 `storage_usage_pcts_json` |
| `cpu_temp_c` also on `MetricSnapshot` L20 | ignore that copy — snapshot only |
| `User`: email is `USERNAME_FIELD` (unique, required), has `is_admin` | `accounts/models.py` |
| Profile POST pattern (`action` field, messages, audit) | `accounts/views.py::profile_view` L309+; `templates/accounts/profile.html` L36–53 (Power Settings) |
| Mail path proven by password reset | `accounts/urls.py` L26–31; templates `accounts/password_reset_email.html` / `_subject.txt`; `settings.py` L225–241 |
| Language selector posts to Django `set_language` (`/i18n/`), cookie 1 year | `templates/partials/_language_selector.html`; `gpu_monitor/urls.py` L7; `settings.LANGUAGE_COOKIE_AGE` |
| `LANGUAGES` = en/pl/de/ru; `LANGUAGE_CODE='en'` | `settings.py` L106–111 |
| No `SITE_URL`/`BASE_URL` setting | `settings.py` |
| Accounts migrations end at `0009`; metrics migrations end at `0064` | `accounts/migrations/`, `metrics_app/migrations/` |
| Accounts checks end at `E007`; metrics checks end at `E101` | `accounts/checks.py`, `metrics_app/checks.py` |
| App-config pattern for checks | `dashboard/apps.py::ready()` imports `checks`; register with `@register('<label>')` |
| Rig delete cleans related rows explicitly | `dashboard/views.py` `rig_delete` ~L846–857 |
| Deploy scripts auto-copied from `deploy/`; cron entries installed manually | `scripts/sync_to_opt.sh` L137–146; `DEPLOYMENT_GUIDE.md` |
| Logrotate stanzas per log file | `deploy/logrotate.conf` |
| i18n TSV is source of truth; `.mo` committed | `docs/I18N.md`; `scripts/i18n_*.py` |

No `alerts` app, catalog, state table or command exists — greenfield.

---

## 2. Files

```
gpu_monitor/alerts/
  __init__.py
  apps.py                       # AlertsConfig, ready(): from . import checks
  models.py                     # AlertRule, AlertState, AlertEvent
  rules.py                      # RuleSpec catalog + snapshot extractors
  checks.py                     # alerts.E001 (catalog), alerts.E002 (no timeseries import)
  admin.py                      # read-friendly admin for the 3 models
  management/commands/check_alerts.py
  migrations/0001_initial.py
  tests.py
gpu_monitor/accounts/
  models.py                     # + User.language
  middleware.py                 # NEW SyncUserLanguageMiddleware
  migrations/0010_user_language.py
  tests.py                      # + language sync tests
gpu_monitor/templates/accounts/profile.html     # Alerts section after Power Settings (L53)
gpu_monitor/templates/alerts/alert_email.txt    # NEW
gpu_monitor/templates/alerts/alert_email_subject.txt  # NEW
gpu_monitor/gpu_monitor/settings.py            # INSTALLED_APPS += alerts, MIDDLEWARE, SITE_URL
gpu_monitor/deploy/check_alerts.sh             # NEW cron wrapper (flock)
gpu_monitor/deploy/logrotate.conf              # + logs/alerts.log stanza
docs/DEPLOYMENT_GUIDE.md                       # cron entry, SITE_URL, log table
docs/GPU_Rig_Monitoring_Architecture.md       # §4.1 apps, §4.7 cron, §6.1 tables, §8.2 logs
gpu_monitor/dashboard/views.py                 # rig_delete: clean AlertState/AlertEvent
i18n/ui_strings.tsv                            # + new msgids (profile, rules, mail)
```

---

## 3. Data model (`alerts/models.py`, migration `0001_initial`)

```python
class AlertRule(models.Model):          # the user's choice, one row per catalog rule
    user       = FK(AUTH_USER_MODEL, CASCADE, related_name='alert_rules')
    rule_key   = CharField(max_length=64)
    is_enabled = BooleanField(default=False)
    threshold  = FloatField(null=True, blank=True)     # null for status rules
    updated_at = DateTimeField(auto_now=True)
    # Meta: db_table='alerts_alertrule'; unique_together (user, rule_key)

class AlertState(models.Model):         # current state, one row per subject
    class State(TextChoices):
        OK = 'ok'; PENDING = 'pending'; FIRING = 'firing'
    user      = FK(AUTH_USER_MODEL, CASCADE, related_name='alert_states')
    rule_key  = CharField(max_length=64, db_index=True)
    rig       = FK('rigs.Rig', CASCADE, related_name='alert_states')
    subject   = CharField(max_length=64, blank=True, default='')  # '', 'gpu:0', 'disk:/dev/sda'
    state     = CharField(max_length=10, choices=State.choices, default=State.OK, db_index=True)
    breach_since = DateTimeField(null=True, blank=True)
    fired_at     = DateTimeField(null=True, blank=True)
    resolved_at  = DateTimeField(null=True, blank=True)
    last_value   = FloatField(null=True, blank=True)
    updated_at   = DateTimeField(auto_now=True)
    # Meta: db_table='alerts_alertstate'
    #   UniqueConstraint (user, rule_key, rig, subject)  name='uniq_alert_state'
    #   Index (user, state)

class AlertEvent(models.Model):         # outbox + history; one row per transition
    class EventType(TextChoices):
        TRIGGERED = 'triggered'; RECOVERED = 'recovered'; SUPPRESSED = 'suppressed'
    user      = FK(AUTH_USER_MODEL, CASCADE, related_name='alert_events')
    rule_key  = CharField(max_length=64)
    rig       = FK('rigs.Rig', CASCADE, related_name='alert_events')
    subject   = CharField(max_length=64, blank=True, default='')
    event_type = CharField(max_length=12, choices=EventType.choices)
    value     = FloatField(null=True, blank=True)
    message   = TextField(blank=True, default='')      # plain-English audit text (not localised)
    delivered = BooleanField(default=False)            # False = still to send / failed
    attempts  = PositiveSmallIntegerField(default=0)
    error     = CharField(max_length=500, blank=True, default='')
    created_at = DateTimeField(auto_now_add=True, db_index=True)
    # Meta: db_table='alerts_alertevent'; Index (user, delivered), Index (rig, -created_at)
```

Design notes:
- **`AlertEvent` is the outbox.** A transition inserts an event with `delivered=False`;
  the send pass marks `delivered=True`. Undelivered events are retried on the next run
  — no second outbox column needed.
- **`AlertState` carries no notification flags.** `fired_at`/`resolved_at`/`last_value`
  are for state transitions and a future UI; delivery state lives on the event.
- **`suppressed` type is reserved and unused**: enum present so a future suppression
  feature would not need a migration; no code path writes it (maintenance mode was
  rejected in the §16 review).
- Rig delete: `rig.delete()` cascades states/events via FK, and `rig_delete` in
  `dashboard/views.py` also cleans the alert tables explicitly beside the other
  `*_objects.filter(rig_uuid=…)` calls (keeps the existing pattern and works even if
  the cascade ever changes).

---

## 4. Catalog (`alerts/rules.py`)

```python
@dataclass(frozen=True)
class Threshold:
    default: float; min: float; max: float; unit: str; clear_margin: float

@dataclass(frozen=True)
class RuleSpec:
    key: str                       # stored in rule_key
    label: str                     # English msgid, translated at display/render time
    description: str               # English msgid
    group: str                     # 'status' | 'temperature' | 'storage'
    default_enabled: bool
    threshold: Threshold | None    # None for status rules
    duration_s: int                # 0 = fire on first observation
    is_status: bool = False
    extract: Callable[[LatestSnapshot], list[tuple[str, float]]] | None = None

RULES: dict[str, RuleSpec]        # insertion order = profile display order
```

| Key | `default_enabled` | threshold (default / bounds / margin) | duration | extract from `LatestSnapshot` |
|-----|-------------------|----------------------------------------|----------|-------------------------------|
| `rig_offline` | **True** | — | 0 | status rule: `Rig.status == 'offline'` |
| `rig_recovered` | **True** | — | 0 | status rule: recovery mail for the episode |
| `gpu_temp` | False | 85 °C / 50–110 / 5 | 600 s | `[(f'gpu:{i}', t) for i, t in enumerate(gpu_temps_json) if t is not None]` |
| `cpu_temp` | False | 85 °C / 50–110 / 5 | 600 s | `[('', cpu_temp_c)]` if not None else `[]` |
| `storage_usage` | False | 90 % / 50–100 / 5 | 600 | `zip(storage_devices_json, storage_usage_pcts_json)` → `(f'disk:{dev}', pct)` |
| `memory_usage` | False | 95 % / 50–100 / 5 | 600 s | `mem_used_bytes / mem_total_bytes * 100` if both non-zero |

- `rig_recovered` has **no `AlertState` rows**; it is a flag read from `AlertRule` when
  deciding whether a `rig_offline` resolution mails. State rows exist only for rules
  that can be pending/firing.
- `gpu:<index>` and `disk:<device>` are the subject keys; a display helper turns them
  into "GPU 0" / "disk /dev/sda" (both `translate`-able msgids, not f-strings of a
  sentence).
- `memory_usage` computes a ratio, not a stored % field — no new column required.

---

## 5. Evaluation (`alerts/management/commands/check_alerts.py`)

```
check_alerts [--dry-run] [--verbose]
```

Per run:
1. `now = timezone.now()`.
2. Load all `AlertRule` rows once. Build `enabled_by_user`: for each user that has
   any effective-enabled rule (row value or catalog default). **Users with none are
   dropped here** — before any `Rig` or `LatestSnapshot` query (§1.3).
3. For each remaining user:
   - `rigs = {r.uuid: r for r in Rig.objects.filter(owner=user)}` (skip if empty)
   - `snaps = {s.rig_uuid: s for s in LatestSnapshot.objects.filter(rig_uuid__in=rigs)}`
     — **one** snapshot query per user.
   - `states = {(rule_key, rig_id, subject): state for state in AlertState...filter(user=user)}`
4. Evaluate each enabled rule:
   - **Status (`rig_offline`)**: desired = `rig.status == OFFLINE`.
     `ok → firing` → insert `triggered` event, `fired_at=now`, `fired_at` also records
     the episode. `firing → ok` → insert `recovered` event **only if** `rig_recovered`
     is enabled for this user **and** the trigger event was delivered; otherwise close
     the state silently. A rig that goes `online → stale → online` never reaches
     `offline`, so no mail and no `back online` mail either.
   - **Threshold rules**: for each `(subject, value)` reading, compare to the user's
     threshold `T` (or catalog default), clear at `T - clear_margin`:
     ```
     ok  --(value >= T)-----------------> pending  (breach_since=now)
     pending --(still >= T, now-breach_since >= duration)--> firing (queue triggered)
     pending --(value < T)---------------> ok      (silent, nothing was sent)
     firing  --(value < T - margin)------> ok      (queue recovered)
     ```
     `last_value` updated on every observation. `null` readings are skipped (not a
     breach, not a clear).
   - **Vanished subjects**: state rows for this rule/rig whose subject is no longer in
     the snapshot (GPU pulled, disk unplugged) → `ok`, `resolved_at=now`, no mail.
   - **Non-ONLINE rigs**: metric rules skipped entirely (snapshot may be hours old).
5. **Cancellation rule**: when a state resolves before its `triggered` event was sent
   (`delivered=False`), delete that undelivered event and do not create `recovered` —
   a user who never heard of the problem is not told it went away.
6. Write state changes (`update_or_create` on the unique key) and new events in one
   transaction per user; `flock` in the cron wrapper keeps runs serial.
7. **Send pass** (outside the transaction, after all users are evaluated):
   for each user with `AlertEvent(delivered=False)`: render **one** mail listing all of
   that user's pending events (an 8-GPU rig → 8 lines in one mail). On success set
   `delivered=True`; on failure increment `attempts`, store `error[:500]`, log, and
   leave `delivered=False` for next run.

`--dry-run`: build and print the transitions without writing or sending (used by
tests and for debugging a rule threshold on the server).

---

## 6. Mail (`templates/alerts/`) — same path as password reset

```python
# inside the send pass, per user
with translation.override(user.language or settings.LANGUAGE_CODE):
    subject = render_to_string('alerts/alert_email_subject.txt', ctx).strip()
    body    = render_to_string('alerts/alert_email.txt', ctx)
try:
    EmailMessage(subject, body, settings.DEFAULT_FROM_EMAIL, [user.email]).send()
except Exception as exc:              # SMTP error, malformed address, bad header
    ...record attempts/error, log, continue with the next user
```

- Templates use `{% translate %}` / `{% blocktranslate %}` — extracted the same way as
  `accounts/password_reset_email.html`; strings go into `i18n/ui_strings.tsv`.
- **Subject, no plural forms** (avoids `pl`/`ru` 3-form plurals): single event →
  `[GPU Rig] <rig>: <rule label> <value>`; several → `[GPU Rig] <rig1>, <rig2> (+N)`.
- **Body**: one block per event — rig name, rule label, subject label (GPU 0 / disk),
  value vs threshold, triggered/recovered, timestamp (UTC as the project stores it),
  and a rig link when `SITE_URL` is set.
- Context values are pre-formatted in Python inside the override (`gettext(spec.label)`,
  `gettext('GPU')`, unit symbol) so the template stays simple and all translated text
  respects the language switch.
- Reset view sends per request event; here it is one batched mail per user per run, and
  the language is forced because cron has no request.

**Settings additions:**
```python
SITE_URL = os.environ.get('SITE_URL', '').rstrip('/')   # e.g. https://rigs.example.com
```
`rig_url = f"{SITE_URL}{reverse('dashboard:rig-detail', args=[rig.uuid])}"` when set,
omitted otherwise. Documented in `DEPLOYMENT_GUIDE.md` `.env` section.

---

## 7. Profile UI + validation

`templates/accounts/profile.html` — new section after Power Settings (L53), same card
style, `form action="{% url 'accounts:profile' %}"` with
`<input type="hidden" name="action" value="update_alert_rules">`:

- Recipient row: read-only `{{ user.email }}` ("Alerts are sent to your login email").
- Rules table: columns **Enabled** (checkbox `rule_<key>_enabled`), **Rule** (label +
  description as small text), **Threshold** (`rule_<key>_threshold`, number input with
  `min`/`max`/`step`, unit shown; hidden for status rules).
- Explicit labels and headers (no placeholder-only fields), per the project's
  layout convention. Groups: Rig status / GPU temperature / CPU and memory / Disk.
- Single Save button → `accounts/views.py::profile_view` new `elif action ==
  'update_alert_rules'` branch:
  - reads each rule's checkbox (absent = False) and threshold;
  - validates thresholds against `spec.threshold.min/max` (invalid → `messages.error`
    with the rule label, **no partial save**);
  - `transaction.atomic()` upsert of one `AlertRule` per catalog rule with the explicit
    `is_enabled`;
  - `log_audit_event(request, 'alerts.rules_updated', 'User', user.id, {enabled_keys: …})`;
  - `messages.success(...)`, redirect back to profile.
- Unknown rule keys in POST are ignored; thresholds for status rules are stored as
  `null`.

---

## 8. Language field + middleware

`accounts/models.py`:
```python
language = models.CharField(max_length=8, choices=settings.LANGUAGES, blank=True, default='')
```
Migration `accounts/0010_user_language.py` (plain `AddField`, default `''` — no data
migration).

`accounts/middleware.py`:
```python
class SyncUserLanguageMiddleware:
    def __init__(self, get_response): ...
    def __call__(self, request):
        response = self.get_response(request)
        if request.user.is_authenticated and not request.path.startswith('/i18n/'):
            cookie = request.COOKIES.get(settings.LANGUAGE_COOKIE_NAME)
            valid = dict(settings.LANGUAGES)
            if cookie in valid and cookie != request.user.language:
                request.user.language = cookie
                request.user.save(update_fields=['language'])
            elif cookie is None and request.user.language:
                response.set_cookie(settings.LANGUAGE_COOKIE_NAME, request.user.language,
                                    max_age=settings.LANGUAGE_COOKIE_AGE)
        return response
```
- Placed in `MIDDLEWARE` after `AuthenticationMiddleware` (needs `request.user`) and
  after `LocaleMiddleware` (logical order); commented why.
- `/i18n/` is skipped: `set_language` sets the cookie on its own response, so the sync
  would otherwise write the previous language over the new choice. The next request
  syncs it.
- Any request with a cookie differing from the DB row (including the first request of
  an existing user whose language was picked before this feature) updates the row —
  no backfill migration.
- Optional branch in the same middleware sets the cookie from `user.language` when no
  cookie exists, so the saved language follows the account across browsers.

---

## 9. Checks and tests

**System checks (`alerts/checks.py`, imported in `alerts/apps.py::ready()`):**
- `alerts.E001` — catalog consistency: unique keys, key format, mutually exclusive
  `is_status`/`extract`, threshold `min < default <= max`, `0 <= clear_margin < default`,
  `duration_s >= 0`, every `default_enabled` is bool. Fails the deploy if a rule is
  misconfigured instead of silently firing nothing.
- `alerts.E002` — forbidden-source guard: read `rules.py` and
  `management/commands/check_alerts.py` source and error if `MetricSnapshot`,
  `GPUMetric`, or `StorageMetric` appear. This is the defense for "60 s cron scans the
  timeseries tables" — the repo already has source-scanning checks (dashboard checks
  scan templates/JS).
- `accounts.E008` — `MIDDLEWARE` contains `accounts.middleware.SyncUserLanguageMiddleware`
  (mirrors the existing config-presence checks; add only if the accounts check file
  has that pattern — check before adding).

**Unit tests (`gpu_monitor/alerts/tests.py`, `accounts/tests.py`; `locmem` email
backend via `override_settings`):**
1. Catalog check returns no errors; one test per catalog rule has an extractor or
   `is_status`.
2. Profile save: enables rows + thresholds; invalid threshold rejected with no save;
   unchecking everything stores `is_enabled=False` for all rules.
3. Disabled user: zero `LatestSnapshot` queries and zero mail.
4. Duration: `gpu_temp` stays above threshold → `pending` at first run, `firing` and
   mail only after `duration_s` (freeze time).
5. Hysteresis: drop to `T - margin + 1` keeps firing; drop below `T - margin` resolves
   and mails `recovered`.
6. Status: `online → stale → online` sends nothing; `stale → offline` mails once;
   `offline → online` mails `recovered`; staying offline sends nothing more.
7. Recovery flag off: `rig_offline` still fires; no `recovered` mail.
8. Batch: two hot GPUs on one rig → one mail, two events, two state rows.
9. Bad recipient: user A's address raises from the backend; user B still gets mail;
   A's event has `delivered=False`, `attempts=1`, error set; command does not raise.
10. Retry: backend fails then succeeds → exactly one delivered mail overall, second
    run sends nothing.
11. Trigger pending + clear before delivery → no events left undelivered, no mail.
12. Subject vanished (GPU removed) → state resolves silently.
13. Admin (`is_admin=True`) receives nothing for another user's rig.
14. Language: `user.language='pl'` → subject/body are Polish; `'en'` fallback when `''`.
15. Middleware: cookie → `user.language` saved; `/i18n/` skipped; no-cookie branch sets
    cookie from stored language.
16. Query audit: capture queries during one run and assert no
    `metrics_metricsnapshot` / `metrics_gpumetric` / `metrics_storagemetric` reads, and
    one `metrics_latest_snapshot` query per evaluated user.

**Standalone script** `tests/test_alerting_defense.py` (no writes): catalog wiring,
check ids registered, `check_alerts` module imports no timeseries model, templates and
URL names present — follows `tests/test_pcie_throughput_defense.py`.

---

## 10. Deploy / docs

- `gpu_monitor/deploy/check_alerts.sh` — copy of the `update_rig_status.sh` shape:
  `cd /opt/gpu_monitor`, activate venv, export `.env`, then
  `flock -n /tmp/gpu_monitor_check_alerts.lock python manage.py check_alerts >> logs/alerts.log 2>&1`.
  (flock precedent: the agent cron wrapper.)
- Cron entry documented in `DEPLOYMENT_GUIDE.md`:
  `* * * * * root bash /opt/gpu_monitor/deploy/check_alerts.sh` in `/etc/cron.d/monitoring-alerts`
  — installed manually, like the rig-status cron (the sync script copies the file but
  does not install cron).
- `deploy/logrotate.conf`: `logs/alerts.log` stanza matching `rig_status.log`; note the
  file must be re-copied to `/etc/logrotate.d/gpu-monitor`.
- `DEPLOYMENT_GUIDE.md`: cron section, `.env` `SITE_URL` row, log table row.
- `Architecture.md`: §4.1 Django apps table (+ `alerts`), §4.7 cron table (+ row),
  §6.1 table summary (+ 3 tables), §8.2 log locations (+ `alerts.log`), and a note in
  §5.3/Profile if it lists profile features.
- `scripts/sync_to_opt.sh` needs no change: it copies `gpu_monitor/` and `deploy/`
  wholesale, and migrations are generated/copied by it as usual.
- Skill `gpu-rig-monitoring` (and the project's defense skill) gets a short "alerting"
  section: snapshot-only enumeration rule, AlertState/AlertEvent ownership, delete-path
  entries, i18n TSV workflow for mail templates.
- `FUTURE_FEATURES.md` §1 Status → `PLANNED — docs/future_plans/ALERTING_NOTIFICATIONS_PLAN.md`.

---

## 11. Commit plan (all on `feat/fleet-ops-features`, push after each)

1. `feat(accounts): persist last selected language` — `User.language`,
   `0010_user_language.py`, `SyncUserLanguageMiddleware`, `settings.MIDDLEWARE`,
   `accounts.E008`, tests. Ships alone, touches nothing else.
2. `feat(alerts): rule catalog + state/event models` — app skeleton, `rules.py`,
   models + `0001_initial`, admin, `alerts.E001/E002`, catalog tests, `INSTALLED_APPS`.
3. `feat(alerts): profile rule selection` — profile section, `profile_view` action,
   validation + audit, `ui_strings.tsv` rows (profile strings), i18n rebuild, tests.
4. `feat(alerts): check_alerts command + email delivery` — command, mail templates,
   `SITE_URL` setting, `ui_strings.tsv` rows (mail strings), i18n rebuild, tests
   (states, batching, failure isolation, language, query audit).
5. `chore(alerting): cron wrapper, logrotate, docs` — deploy script, logrotate stanza,
   DEPLOYMENT_GUIDE, Architecture, FUTURE_FEATURES status, `tests/test_alerting_defense.py`,
   skill update.

## 12. Verification before push

```bash
cd gpu_monitor
python manage.py check                                   # alerts.E001/E002, accounts.E008
python manage.py makemigrations --check --dry-run        # no pending migrations
python manage.py test alerts accounts                    # new tests
python3 ../tests/test_alerting_defense.py                # standalone defense script
python3 scripts/i18n_build_po.py && \
python3 scripts/i18n_catalog.py check && \
python3 scripts/i18n_catalog.py compile                  # after TSV edits
/opt/gpu_monitor/venv/bin/python scripts/i18n_audit_coverage.py   # no missing msgids
```
Then a manual smoke on a rig with rules enabled: flip `rig_offline` by stopping the
agent for >10 min (or `--dry-run` at the right moment), confirm one mail, one
`AlertEvent`, one `AlertState` row; re-check that a disabled user's rig produces
nothing.

---

## 13. Risks / pitfalls to respect

- **Never touch timeseries.** If a future rule needs history (idle cost, §5), it gets
  its own aggregator; `check_alerts` must stay snapshot-only. `alerts.E002` guards it.
- **`duration` is sampled, not integrated**: 10 min means observed by ten 60 s runs;
  a metric that spikes between runs is missed by design (cheap and predictable).
- **Do not store thresholds in `AlertState`** — a user changing the threshold must
  re-evaluate existing state on the next run (state holds only the machine state).
- **Emit one mail per user per run.** Do not loop `send_mail` per event — that is the
  8-GPU mail storm.
- **`Rig.status` is owned by `update_rig_status`**; alerts never write it.
- **Delete order**: `rig_delete` must remove alert rows explicitly, like the other
  models keyed by `rig_uuid`.
- **i18n**: rule labels/descriptions are msgids, not f-strings; mail is rendered inside
  `translation.override`, not `activate()` (override restores the previous language
  for the next user in the loop).
- **No `SITE_URL` guess**: if unset, mail has no link rather than a localhost URL.

---

## 14. Follow-up — in-app alert bell (implemented 2027-01-01)

Mail goes out once, on the first occurrence of a transition (no repeats). The dashboard
has no trace of that event afterwards, so the next phase adds a **flashing bell in the
nav bar** for unseen alert events, with a **Clear** action. Spec: `FUTURE_FEATURES.md`
§1.9.

### Model
```python
class AlertEvent(models.Model):
    ...
    seen_at = models.DateTimeField(null=True, blank=True)   # null = unseen in the dashboard
    # Meta index: Index(fields=['user', 'seen_at'])
```
- Migration `alerts/0002_alert_event_seen_at`. Existing rows stay `seen_at=NULL`
  (unseen) — no data migration needed.
- `seen_at` is set only by the Clear action; rows are never deleted by it (the table
  remains the audit log).

### Scope and meaning
- New events = `AlertEvent.objects.filter(user=request.user, seen_at__isnull=True)`.
  Any `event_type`: `triggered`, `recovered`; `suppressed` is a reserved enum value no
  code path writes (never emails); an undelivered trigger cancelled by `check_alerts` is
  deleted and disappears automatically.
- Per user, own rigs only. Admin sees nothing extra — same rule as mail.
- Clear = "I have seen these on the dashboard", not "stop alerting": rules and the cron
  are untouched, and it does **not** re-arm the alert (`AlertState` is not modified).
  No manual re-arm button is added on purpose — re-arming on demand would let a user
  spam the same alert and exhaust the SMTP quota; re-arm happens only when the condition
  clears and breaches again. The Profile page explains this (trigger/clear/re-arm rules
  and the threshold − 5 clear margin) in a "How alerts work" box.

### Views / urls / templates
- `alerts/views.py`:
  - `alert_bell(request)` — `@login_required`, GET. Builds `unseen_count` and the latest
    ~20 unseen events with the same label mapping as mail (`rig_offline` + triggered →
    "Rig offline", `rig_offline` + recovered → "Rig back online", metric rules →
    label + `Alert`/`Cleared`, subject `GPU 0` / `disk /dev/sda`, value, timestamp).
    Renders `alerts/_alert_bell.html`.
  - `clear_alerts(request)` — `@login_required` + `@require_POST`:
    `AlertEvent.objects.filter(user=request.user, seen_at__isnull=True)
    .update(seen_at=timezone.now())`, returns the same partial for HTMX (or redirects).
- `alerts/urls.py`: `dashboard/alerts/bell/` (name `alerts:bell`),
  `dashboard/alerts/clear/` (name `alerts:clear`); included from `gpu_monitor/urls.py`.
- `templates/alerts/_alert_bell.html`: bell button with a count badge; the bell gets
  `animate-pulse` only when `unseen_count > 0` (Tailwind CDN class — no custom CSS).
  Dropdown lists the events and a Clear button (`hx-post`, swaps the partial).
- `base.html`: include the partial in the nav for authenticated users. Poll with
  `hx-get="{% url 'alerts:bell' %}" hx-trigger="every 60s" hx-swap="innerHTML"` — same
  interval as the existing live-metrics poll, one small partial per logged-in tab.
- Strings ("Alerts", "Clear", empty-state text) → `i18n/ui_strings.tsv` + rebuild.

### Tests (to write with the feature)
- Badge counts only this user's unseen events; another user's (or admin's) events are
  not counted.
- Clear sets `seen_at` on the user's rows only, is idempotent, and does not touch other
  users.
- Partial contains `animate-pulse` / badge only when `unseen_count > 0`.
- `bell` and `clear` both require login; `clear` rejects GET (405).
- Undelivered cancelled trigger disappears (no bell event left).
- New event between polls shows up on the next poll (no cache invalidation involved —
  the partial reads the table directly).

### Deploy notes
- `migrate` (applies `alerts/0002`); no new cron, no static files.
- `sync_to_opt.sh` needs no change — the app directory is already synced, templates are
  synced, and no new script is added.

---

## 15. Post-merge verification — DONE on `main` (2027-01-01)

Merged via PR #265 (`5f10af9` → `main` @ `f1d4d38`). Every item from §0–§14 was
re-verified on merged `main` after pull; all checks pass. Nothing from the plan
remains unimplemented.

| Planned item | Status | Evidence on `main` |
|---|---|---|
| §3 `AlertRule` / `AlertState` / `AlertEvent` models | ✅ done | `alerts/models.py`; migrations `0001_initial`, `0002_alertevent_seen_at_and_more` |
| §4 rule catalog (6 rules) | ✅ done | `alerts/rules.py` — `rig_offline`, `rig_recovered`, `gpu_temp`, `cpu_temp`, `storage_usage`, `memory_usage`; groups status/gpu/cpu_memory/storage |
| §5 evaluation engine | ✅ done | `check_alerts` — per-user batch, one snapshot query/user, pending→firing after `duration_s`, clear at `T − clear_margin`, vanished-subject close, cancellation rule, `--dry-run` |
| §6 email (batched, per-user language) | ✅ done | `templates/alerts/alert_email.txt` + subject; `render_to_string` inside `translation.override(user.language)`; one mail per user per run; per-recipient try/except, retry next run |
| §7 Profile rules UI | ✅ done | Profile "Alert Notifications" section + "How alerts work" box; `update_alert_rules` action in `accounts/views.py`; threshold validation, no partial save; audit log entry |
| §8 `User.language` + middleware | ✅ done | `accounts/models.py`, `accounts/middleware.py::SyncUserLanguageMiddleware`, `0010_user_language`; `accounts.E008` |
| §9 checks + tests | ✅ done | `alerts.E001` (catalog), `alerts.E002` (snapshot-only guard), `accounts.E008`; 46 alerts tests + 15 accounts tests pass; `tests/test_alerting_defense.py` 11/11 |
| §10 deploy/docs | ✅ done | `deploy/check_alerts.sh` (flock), logrotate stanza, `DEPLOYMENT_GUIDE.md` §5.9 cron + `SITE_URL` + log table, Architecture doc, i18n TSV rows (msgids 0991+) |
| §14 in-app bell | ✅ done | `alerts/views.py` (`bell`/`bell_count`/`bell_list`/`clear_alerts` POST), `templates/alerts/_alert_bell*.html`, `base.html` desktop+mobile, 60 s HTMX poll, `animate-pulse` only when count > 0 |
| §13 pitfalls respected | ✅ done | snapshot-only reads (`E002`), one mail per user/run, thresholds never in `AlertState`, `Rig.status` untouched by alerts, `rig_delete` cleans alert tables, i18n msgids via `gettext` |

**Verified on `main` @ `f1d4d38` (empirical):**
- `pytest gpu_monitor/alerts/tests.py` — **46 passed**
- `pytest gpu_monitor/accounts/tests.py` — **15 passed**
- `python tests/test_alerting_defense.py` — **11/11 ok**
- `alerts.E001`/`E002`, `accounts.E008` registered and report no errors.

v1 scope cuts that remain in force (unchanged): email only, no admin/fleet copies,
no per-rig/per-tag rule scope, no repeat reminders / acknowledge / quiet hours, no
SMART-health rule until an agent populates `smart_health`, no custom free-form
metrics, no cost/idle rules.

---

## 16. Extension plan — operator-reviewed 2027-01-01 (decisions applied)

Method: candidates were grounded in what the agents **already collect** (verified in
`agent/run.py` and `agent_windows/run.py`) and in fields already present on
`LatestSnapshot` — so nothing below needs an agent schema bump. Proposals were
checked against the v1 decisions (§0) so nothing re-opens a locked decision, and
against the repo's cut-list so nothing rejected is re-proposed.

### 16.0 Review outcome (2027-01-01)

| Candidate | Decision |
|---|---|
| `gpu_fan` rule | ✅ **accepted, implemented** — standard **above** rule: fan speed above threshold → §16.1 |
| `swap_usage` rule | ✅ **accepted, implemented** → §16.1 |
| Alert history page | ✅ **accepted, implemented** → §16.2 |
| `gpu_memory` (VRAM) rule | ❌ rejected → §16.5 |
| `gpu_power` rule | ❌ rejected → §16.5 |
| `disk_temp` rule | ❌ rejected → §16.5 |
| `job_stalled` rule | ❌ rejected → §16.5 |
| Maintenance mode (was §16.3 / FUTURE_FEATURES §6) | ❌ rejected — **removed from both plans** → §16.5 |
| SMTP hardening (§16.3) | proposed — no decision yet |
| Digest "Active alerts" (§16.4) | proposed — no decision yet (rides with FF §7) |

No engine extension was accepted in this round: `direction: 'below'` is **not** added,
and there is no engine, check, schema or migration change in §16.1.

### 16.1 ✅ Implemented rules: `gpu_fan` + `swap_usage` — standard above-threshold rules

Both are plain catalog rows exactly like the v1 six: same `RuleSpec` shape, same
`_eval_metric` path, same `alerts.E001` bounds, same `ok → pending → firing` state
machine (`duration_s`, `clear_margin`, per-subject hysteresis). No `AlertRule` rows
are required (row-less default = `default_enabled=False`, so nobody gets new mail by
surprise), Profile renders them automatically from the catalog, and both read
`LatestSnapshot` only (`alerts.E002` stays green).

**`gpu_fan` — fan speed above threshold** (group `gpu`, subject `gpu:<i>`)

- Data: `gpu_fans_json` (both agents, % fan speed).
- **Above-direction only**, the mirror of the existing six: fires when the reading
  stays **above** the threshold for `duration_s`. Default **80 %**, bounds 40–100,
  `clear_margin` 10 (resolves below 70 %), `duration_s` 600 (i.e. "fan above 80 %
  for 10 minutes").
- Why: a fan pinned at 80 %+ for 10 minutes means the cooling loop is saturated or the
  fan control is broken — the fan is working hard to hold temperature, typically the
  first sign of a dusty/blocked heatsink or a dead sibling fan. It is an early
  warning: `gpu_temp` then fires at the 85 °C limit.
- **No `below` trigger.** A "fan stopped at 0 %" rule is deliberately not supported:
  on zero-RPM-fan GPUs the fan stops at idle, and with low-TDP loads that do not
  raise the temperature much a low-fan rule produces constant false alarms; it would
  need a load/temperature gate the rule engine does not have. `gpu_fan` is used only
  with the standard above trigger.
- Fans reporting `None` (passive-cooled / headless cards) are skipped; indexing the
  per-GPU arrays must be index-safe.

**`swap_usage` — swap pressure** (group `cpu_memory`, subject `''`)

- Data: `swap_used_bytes` / `swap_total_bytes` (both agents).
- Same extractor shape as `memory_usage`: `used / total * 100`.
- Default 80 %, bounds 30–100, `clear_margin` 10, `duration_s` 600.
- Edge: rigs with no swap configured send `swap_total_bytes = 0` → the extractor
  returns no reading → the rule never fires there (correct: no swap, no swap
  pressure). Not an error, not a warning.
- Why: sustained swap-in is the classic silent rig killer (OOM killer, frozen
  containers) — it shows up here *before* it turns into a `rig_offline` mail.

**Status:** ✅ implemented 2027-01-01 (both rules only — no engine change).
Metric-rule sustain raised 5 → 10 minutes on 2027-01-01 (all six metric rules).

**Changes:**

- `rules.py`: two new `RuleSpec` catalog entries; the `gpu` group label is now
  "GPU" (was "GPU temperature" — the group now holds the fan rule too).
- `checks.py`: no change (`alerts.E001` bounds already cover the defaults above).
- `tests/test_alerting_defense.py`: `EXPECTED_RULES` += both keys; the "six catalog
  rules" wording → eight.
- `i18n/ui_strings.tsv`: labels + descriptions for the two rules, en/pl/de/ru.
- Tests: `gpu_fan` fires at the threshold (`>=` engine semantics: 80 fires, 79 does
  not), resolves below 70, `None` fan skipped; no-swap rig never fires; swap ratio
  derived from bytes.
- No migration (no new models or columns), no `RuleSpec` schema change.

### 16.2 ✅ Implemented: alert history page

`AlertEvent` is the audit log but there was **no UI to read it** beyond the last 20
unseen events in the bell dropdown. Added (2027-01-01):

- `/dashboard/alerts/` (`alerts:history`) — per-user alert history page: table of own
  `AlertEvent` rows (newest first), pagination (50/page), filter by rig / rule /
  event type / seen-unseen. Invalid filter values are ignored, not 500s.
- Bell dropdown "View all" link → the page.
- Data already exists (`AlertEvent` keeps all transitions); only views/templates are
  new. Zero change to the evaluation engine, no migration.
- Retention (implemented 2027-01-01): new `cleanup_alert_events` command deletes
  `AlertEvent` rows older than 90 days (`--days` default 90, `--dry-run`,
  `--verbose`), batched like `cleanup_old_data`, with COUNT + DELETE inside the
  try/except (logged, not an abort). Wired into `data_retention.sh` as Phase 5,
  next to `cleanup_audit_log --days=90`. `AlertState` is current state and
  `AlertRule` is config — neither is pruned.
- Also fixed `cleanup_old_data.py`: the per-table `COUNT(*)` query now runs inside
  the same try/except as the DELETE, so a bad table can no longer abort the rest of
  the cleanup run.

### 16.3 Alert delivery hardening (SMTP reliability) — proposed, no decision

- **`alert_digest`** — if `check_alerts`' send pass finds undelivered events older
  than N hours (default 24 h) with `attempts > 0`, include a "still undelivered"
  note in the next successful mail. (The outbox retries forever by design; this makes
  retry failures **visible** instead of silent — matching the project's
  silent-failure hatred.)
- **Retry backoff cap:** give `attempts` a max value after which the event is parked
  with a dedicated error message so logs don't grow unbounded from one bad address.
- **SMTP health self-check**: system check `alerts.E003` — warn when
  `settings.EMAIL_HOST` is empty while any user has enabled rules (a classic
  "configured alerts, never configured SMTP" trap).

### 16.4 Weekly-digest integration (from FUTURE_FEATURES §7) — proposed, no decision

When §7 digest lands, include an "Active alerts" section driven by `AlertState
(state='firing')` — the state rows the v1 design deliberately stored for this
purpose. Do not duplicate delivery: the digest merely **lists** firing alerts; mail
per transition stays the sole push channel (§0.6 unchanged).

### 16.5 Will not be built (rejected in this review + re-confirmed v1 cuts)

**Rejected in the 2027-01-01 review — do not re-propose:**

- `gpu_memory` (VRAM) rule — rejected.
- `gpu_power` rule — rejected.
- `disk_temp` rule — rejected.
- `job_stalled` rule — rejected.
- **Maintenance mode / planned downtime** — rejected, not needed. Removed from
  `docs/FUTURE_FEATURES.md` (former §6 replaced by a pointer, recorded in the
  "Removed from this document" table). The `suppressed` event type stays in
  `AlertEvent.EventType` as a reserved, unused enum value (its docstring no longer
  references the removed §6).
- `direction: 'below'` engine extension — dropped with `gpu_fan` becoming a standard
  above-threshold rule (`job_stalled` was its only other user).

**v1 cuts, re-confirmed:**

- **No Slack/Telegram/webhook channels** — email-only is decision §0.1; channel
  plumbing would add per-channel state, retries and i18n for marginal value on a
  self-hosted single-operator platform. Revisit only with a concrete user request.
- **No per-rig / per-tag rule scoping** — §0/§1.8 cut. `AlertRule` is per-user
  catalog toggles; a scope column would complicate Profile UI and state keys.
- **No repeat reminders / quiet hours** — §0.6: the 3 AM mail is the point of the
  feature. A config gap that silences the 3 AM mail is a bug, not a feature.
- **No manual re-arm button** — deliberately absent (§14): re-arm on demand would
  let a user re-mail an unfixed problem and exhaust SMTP quota.
- **No SMART-health rule yet** — both agents send `smart_health: ''` today
  (verified: `agent/run.py` L736, `agent_windows/run.py` L848/L893). Blocked on
  FUTURE_FEATURES §4 Phase B agent collection work. A rule reading an empty
  string as "healthy" or "failing" is wrong either way — leave it out.
- **No cost/idle rules in `check_alerts`** — §1.8 cut; those need aggregate
  evaluators (§5/§7 of FUTURE_FEATURES), not the 60 s snapshot scanner.

### 16.6 Build order (accepted work)

| Order | Piece | Effort | Reason |
|---|---|---|---|
| 1 | §16.1 `gpu_fan` + `swap_usage` (catalog rows + tests + i18n) | 0.5 day | Pure catalog additions; no engine/check/schema change |
| 2 | §16.2 alert history page | 0.5 day | Read-only views over existing data |
| 3 | §16.3 delivery hardening (E003, backoff, digest note) | 0.5 day | Proposed, not yet decided — silent-failure visibility |
| 4 | §16.4 digest "Active alerts" section | with FF §7 | Proposed, not yet decided — state rows already stored |

Each piece ships as its own branch (`feat/alerts-*`), own tests + system check +
defense updates + i18n TSV rows + doc/skill update, per the repo's defense rule.
