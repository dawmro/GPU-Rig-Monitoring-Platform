# Plan: Localization (i18n) — Polish, German, Russian, English

Status: planning only (no code changes yet).
Target languages: `pl`, `de`, `ru`, plus `en` as the source language and fallback.

## 1. Short answer: which library?

Use **Django's built-in i18n framework** (GNU gettext). No third-party library is
required:

- `django.utils.translation` (`gettext`, `gettext_lazy`, `ngettext`, `pgettext`)
- `{% load i18n %}` template tags (`{% translate %}`, `{% blocktranslate %}`,
  `{% blocktranslate count %}`)
- `LocaleMiddleware` + `django.views.i18n.set_language`
- `django.views.i18n.JavaScriptCatalog` for the hardcoded strings in `static/js/*.js`

Django 6.1.1 (currently installed in `/opt/gpu_monitor/venv`) ships compiled
translations for `pl`, `de`, `ru` for Django's own messages (auth, admin,
forms), so framework UI (admin, password validators, default form errors) is
localized automatically once a language is activated.

Optional, not required:

| Library | Purpose | Verdict |
|---|---|---|
| `django-rosetta` 0.10.4 | Web UI for translators to edit `.po` files (tested against Django 6.0) | Nice-to-have for 3 non-English languages |
| `django-modeltranslation` / `django-parler` | Translate *database content* (model fields) | **Not needed** — rig names, tag names, emails are user data; they should not be translated |
| `django-statici18n` | Precompiled JS catalogs | Not needed — built-in `JavaScriptCatalog` is enough |
| `Babel` | Locale-aware date/number formatting in Python | Not needed — Django's `formats`/`date_format` covers this |

## 2. Current state (verified in code)

| Area | Finding |
|---|---|
| Settings | `LANGUAGE_CODE = 'en-us'`, `USE_I18N = True`, **no** `LocaleMiddleware`, **no** `LANGUAGES`, **no** `LOCALE_PATHS`, no `locale/` directory |
| URLs | All routes unprefixed; `ROOT_URLCONF` includes apps at root; API at `/api/v1/...`; no `i18n_patterns` |
| Templates | 29 HTML templates. **1 of 29** already uses i18n (`accounts/password_reset_email.html`, with 5 `trans`/`blocktrans` tags). `password_reset_subject.txt` is plain English |
| Translatable volume | ~695 visible text nodes + ~185 `title`/`placeholder`/`aria-label` attributes ≈ **880 strings, ~540 unique**. Heaviest: `_report_table.html` (149 text + 115 tooltips), `_metrics_cards.html` (133), `vast_ai/report.html` (133), `add_rig.html` (87) |
| Python user-facing strings | ~43 `messages.*` calls in `accounts/views.py`, plus rate-limit response in `dashboard/views.py`, ~10 JSON error messages in `metrics_app/views.py`, Vast.ai errors in `vast_ai/views.py`, admin messages in `accounts/admin.py` |
| JS strings | `app-base.js` ("Loaded @", "Show/Hide emails"), `chart-runtime.js` ("Loading chart data...", "Unable to load chart data."), `chart-loaders.js` ("No data available for this period.", "Unnamed series"), `chart-base.js` ("Active job" / "No active job" legend) |
| Server-generated labels (cached!) | `dashboard/views.py` `gpu_robust_metric_labels` (8 labels), `UTILIZATION_BANDS` (`Low`/`Medium`/`High`), conditional-temperature `reason` prose; `metrics_app/views.py` chart dataset labels (`Uptime (days)`, `Errors/min`, `Active Job`, `Load 15m`, `Core 1`, `Disk Usage %`, `Unknown`) and `_safe_gpu_label` |
| Audit log | Action codes (`rig.deleted`, `apikey.created`, …) stored in DB; `templates/audit/_log_description.html` renders English descriptions — good design, translations belong in the template |
| Formats | `|date:"M d, Y H:i:s"` (English month), `|date:"Y-m-d H:i"` hardcoded patterns; `last_seen_short` filter does `timesince().replace('days','d')…` on **English words**; `time_since` emits `d/h/m` |
| Models | `Rig.Status` labels `Online/Stale/Offline`; default name `'Unnamed Rig'` (also in `metrics_app/views.py` ingest path); `User` has no language preference field |
| Deployment | `scripts/sync_to_opt.sh` syncs app dirs + `templates/` + `static/` but **not** `gpu_monitor/locale/`; `.gitignore` ignores `*.mo` and `*.pot`; `gettext` CLI is **not installed** on this machine (`msgfmt`/`xgettext` missing) |

## 3. Recommended architecture

### 3.1 URL strategy: cookie/session, not `i18n_patterns`

Recommendation: **no URL prefixes** (`/pl/...`). Use `LocaleMiddleware` with a
`django_language` cookie, a language switcher in the nav, and a nullable
`User.language` field for a per-account default.

Why:

- The UI is an authenticated monitoring tool, not SEO content. Localized URLs
  add complexity without benefit.
- HTMX partial endpoints (`/dashboard/rigs/<uuid>/metrics/`, `.../report/`)
  and the chart JSON endpoint are fetched by JS relative to the current page.
  Prefixes work with `{% url %}`, but relative/absolute hardcoded paths do not —
  e.g. `dashboard/views.py` sets `response['HX-Redirect'] = '/dashboard/rigs/'`.
- Agent-facing `/api/v1/ingest/` must stay language-neutral and unprefixed.
- Nginx/proxy caches by URL; cookie-based language avoids per-language URL
  fan-out and cache variants.

Alternative if localized URLs are ever required: wrap only the HTML page routes
in `i18n_patterns(...)` and keep `include('metrics_app.urls')` (API) and the
agent endpoint outside it; then replace every hardcoded path with `reverse()`
and audit JS URL building. Cost > benefit today.

### 3.2 Settings changes (`gpu_monitor/gpu_monitor/settings.py`)

```python
from django.utils.translation import gettext_lazy as _

LANGUAGE_CODE = 'en'
LANGUAGES = [
    ('en', _('English')),
    ('pl', _('Polish')),
    ('de', _('German')),
    ('ru', _('Russian')),
]
LOCALE_PATHS = [BASE_DIR / 'locale']  # gpu_monitor/locale/

MIDDLEWARE = [
    ...
    'django.contrib.sessions.middleware.SessionMiddleware',
    'django.middleware.locale.LocaleMiddleware',   # after Session, before Common
    'django.middleware.common.CommonMiddleware',
    'django.contrib.auth.middleware.AuthenticationMiddleware',
    ...
]
```

Notes:

- Keep `USE_I18N = True`. `USE_L10N` is removed in Django 5+ (localization of
  formats is always on); do not add it.
- `LocaleMiddleware` must sit **after** `SessionMiddleware` and **before**
  `CommonMiddleware`. `AuthenticationMiddleware` comes after it, so
  `LocaleMiddleware` cannot read `request.user` — a per-user preference needs a
  small middleware after `AuthenticationMiddleware` (see 3.3).
- Default `LANGUAGE_COOKIE_NAME = 'django_language'`, `LANGUAGE_COOKIE_AGE` one
  year, `LANGUAGE_COOKIE_SAMESITE = 'Lax'` (matches session settings).
- Optional formatting knobs: `USE_THOUSAND_SEPARATOR = True`,
  `DECIMAL_SEPARATOR`/`THOUSAND_SEPARATOR` come from locale formats. Do **not**
  hardcode; if pl/de/ru should show `1 234,5`, enable thousand separator and let
  locale formats decide. Check `|floatformat` outputs inside JS-parsed markup
  before enabling (see 6.2).
- Time zone is unrelated but adjacent: keep `TIME_ZONE = 'UTC'` for storage, and
  optionally add a per-user display timezone later. Not part of this plan.

### 3.3 Per-user language preference

1. `accounts/models.py`: add `language = models.CharField(max_length=10, blank=True, default='')`
   (blank = follow cookie/browser). Migration `accounts/0008_user_language`.
2. Custom middleware (e.g. `accounts/middleware.py: UserLanguageMiddleware`),
   placed **after** `AuthenticationMiddleware`:

   ```python
   if request.user.is_authenticated and request.user.language:
       translation.activate(request.user.language)
       request.LANGUAGE_CODE = translation.get_language()
   ```

   It runs after `LocaleMiddleware`, so it overrides cookie/browser detection.
   The language switcher writes both the cookie and `request.user.language`.
3. A Django system check in `accounts/checks.py` (consistent with the project's
   defense pattern): verify `LocaleMiddleware` present & ordered,
   `LOCALE_PATHS` exists, every `LANGUAGES` code has a `locale/<code>/LC_MESSAGES/django.mo`,
   and `en` is present. Fails `manage.py check` on misconfiguration.

### 3.4 Language switcher UI

- Use Django's built-in `set_language` view:
  `path('i18n/', include('django.conf.urls.i18n'))` (or a thin custom POST view
  that also saves `User.language`).
- A `<form>` in `base.html` (desktop + mobile nav) with a `<select name="language">`
  of `LANGUAGES`, `{% csrf_token %}`, hidden `next` = `{{ request.get_full_path }}`.
  A POST form is preferable to `?language=` GET links because it persists the
  cookie server-side and works for HTMX pages too.

## 4. Template changes (the bulk of the work)

### 4.1 Per-file mechanics

For **every** template that has text (29 templates):

1. `{% load i18n %}` in the template itself. `{% extends %}` does **not** inherit
   `load` — every child template and every `{% include %}`d partial that uses
   translated text needs its own `load i18n`.
2. `base.html`: `<html lang="{{ LANGUAGE_CODE }}">` using
   `{% get_current_language as LANGUAGE_CODE %}` (needs `{% load i18n %}`).
3. Static text → `{% translate "Fleet Overview" %}`.
4. Sentences with variables → `{% blocktranslate %}Rig {{ name }} deleted{% endblocktranslate %}`
   with named placeholders where word order matters.
5. Attributes → `title="{% translate 'Rename rig' %}"`,
   `placeholder="{% translate 'Search rigs...' %}"`,
   `aria-label="{% translate 'Menu' %}"`.
6. HTML inside a sentence: use `{% blocktranslate %}` + `{{ var }}` placeholders;
   do not nest tags inside `{% translate %}`. For `<strong>` emphasis, either
   accept plain text in the translation or use named placeholders and rebuild
   markup in the template (`{% blocktranslate with name=... %}…{% endblocktranslate %}`
   cannot contain raw HTML in the msgid if translators must reorder it; keep
   emphasis outside the translated unit or use `{% blocktranslate trimmed %}`).

### 4.2 Pluralization (critical for pl/ru)

English has 2 plural forms; Polish and Russian have 3 (`one` / `few` / `many`).
`{{ n }} rig{{ n|pluralize }}` only handles 2 and **cannot** be translated
correctly. Replace with:

```django
{% blocktranslate count counter=total_count %}One rig{% plural %}{{ counter }} rigs{% endblocktranslate %}
```

Affected examples found:

- `rig_list.html`: `{{ total_count }} rigs`, `online/stale/offline` counts
- `rig_detail.html`: `{{ container_history|length }} state changes`,
  `{{ error_history|length }} errors`
- `accounts/_key_row.html`, `api_keys.html`, `admin_transfer_keys.html`,
  `tags.html`: `{{ key.rig_count }} rig{{ key.rig_count|pluralize }}` and
  "This key is used by N rigs…"
- `audit/_log_description.html`: `({{ ... }} rigs affected)`
- `_metrics_cards.html`: `Top Processes (N total)`, Docker `(N)`
- `_report_table.html`: "N samples used / excluded"
- `vast_ai/report.html`: "Last N days", "Daily Earnings (N days)"

### 4.3 Sentences split across lines / word order

`templates/audit/_log_description.html` currently concatenates fragments with
`<strong>` elements between them:

```django
Transferred API key {% audit_target_name log as target_name %} <strong>"{{ target_name }}"</strong>
from <strong>{{ from }}</strong> to <strong>{{ to }}</strong>
```

German/Russian/Polish word order differs ("von … an …", "z … do …"). Rewrite
each branch as one `{% blocktranslate %}` with named placeholders so the whole
sentence is a single msgid. The same applies to `tag.added`/`tag.removed`
("Added tag X to rig Y").

Long tooltip prose in `_report_table.html` (~115 `title=` attributes) should be
translated as whole sentences; do not try to compose them from fragments.

### 4.4 Chart card titles

`rig_detail.html` passes titles as `{% include ... with title="GPU Temperature" %}`.
String literals in `{% include with %}` cannot be translated inline. Pattern:

```django
{% translate "GPU Temperature" as t_gpu_temp %}
{% include "partials/_chart_card.html" with canvas_id="chartGpuTemp" title=t_gpu_temp %}
```

There are ~29 chart cards; alternatively move the title/`canvas_id`/`comment`
definitions into a view-built list of dicts with `gettext` and loop in the
template — fewer repetitive tags but a bigger view change. Either is fine; the
`as` pattern is the smallest diff.

### 4.5 Dates and numbers

- `_report_table.html`: `|date:"M d, Y H:i:s"` → use `{{ value|date:"SHORT_DATETIME_FORMAT" }}`
  or `|date:"DATETIME_FORMAT"` so month names follow the active locale.
- `|date:"Y-m-d H:i"` is locale-neutral but not localized. Decide per product
  need; if changed, use `SHORT_DATETIME_FORMAT`.
- Keep `{{ value|floatformat:2 }}` — Django localizes decimal separator when
  localization is on. **Verify** nothing parses these strings in JS
  (`parseFloat` on rendered markup); chart data comes from JSON so it is safe,
  but `rig-detail.js`/`app-base.js` must be checked before enabling
  `USE_THOUSAND_SEPARATOR`.
- `|timesince`/`|naturaltime` are already localized by Django; see 5.3 for the
  custom filter that is not.

### 4.6 Email templates

- `password_reset_email.html` already has `{% trans %}`/`{% blocktrans %}`;
  switch `blocktrans` → `blocktranslate` (alias is legacy), add `{% load i18n %}`
  at top (present) and translate the closing brand line only if desired
  (brand names usually stay).
- `password_reset_subject.txt`: add `{% load i18n %}` and
  `{% translate "Password Reset Request — GPU Rig Monitor" %}`, keep it one line
  with no stray newlines (Django rejects multi-line subjects).
- Django's `PasswordResetView` form labels/errors come from Django's own `pl/de/ru`
  catalogs once the locale is activated.

## 5. Python changes

### 5.1 Views and messages

- Import once at module top: `from django.utils.translation import gettext_lazy as _`
  (no inline imports — project convention). Use `gettext` (eager) inside request
  handlers where the string is immediately formatted; `gettext_lazy` for
  module-level constants and model field choices.
- Replace `messages.error(request, 'Passwords do not match')` with
  `messages.error(request, _('Passwords do not match'))`.
- f-strings cannot be msgids. Convert:
  `f'Key "{key.name}" revoked'` → `_('Key "%(name)s" revoked') % {'name': key.name}`.
  Same for `f'Key "{name}" deleted permanently'`,
  `f'Tag "{tag.name}" created/updated/deleted'`,
  `f'Transferred {transferred} key(s) from {source} to {target}.'` (use
  `blocktranslate`-style two-form handling or `ngettext` for "key(s)"), and the
  Vast.ai `messages.error(...)` multi-line strings.
- `dashboard/views.py: rate_limit()` returns plain-text English
  `'Rate limit exceeded. Please slow down.'` → `_('Rate limit exceeded. Please slow down.')`.
- `dashboard/views.py` `_build_gpu_title` default `'Unknown'`/`'N/A'` and
  `_derive_primary_ip` sentinel `'—'` → translate labels via `_()` where they are
  user-facing; keep `'—'` as a symbol.
- `accounts/admin.py` messages (`'Select a target user.'`, etc.) are admin-facing
  → translate too.
- `dashboard/views.py: rig_delete` hardcoded `HX-Redirect` → use
  `reverse('dashboard:rig-list')` while touching the file (needed only if URL
  prefixing is ever adopted, but it is a latent bug either way).

### 5.2 Cached content — must be language-aware

This is the main correctness trap. Two caches hold **rendered/derived English
strings**, and their keys do not include the language:

| Cache | Key | Problem |
|---|---|---|
| `dashboard/views.py: htmx_report_data` | `report_{uuid}_{range_hours}` | Value contains `gpu_robust_stats[*]['label']` (`Core Utilization`, `Power Draw`, …) and conditional-temperature `reason` prose |
| `metrics_app/views.py: ChartDataView` | `chart_{uuid}_{version}_{metric}_{range}_{bucket}_{window}_g…` | Value contains dataset labels (`Uptime (days)`, `Errors/min`, `Active Job`, `Core 1`, `Load 15m`, `Disk Usage %`, `Unknown`) |
| `dashboard/views.py: _fetch_rig_metrics` | `lsnap_{uuid}` | ORM object only — safe |

Fix (do both):

1. Include `get_language()` in the cache key for `report_*` and `chart_*`
   (bump `chart_version` handling if needed).
2. Do not store translated text in the cached dict where avoidable:
   - `gpu_robust_stats`: store a stable `field` (already stored) and translate the
     display label in the template (`{% translate %}`/mapping), or apply
     `gettext` at render time.
   - conditional-temperature `reason` prose → store a **reason code**
     (`'compacted_range'`, `'no_samples'`) and render the sentence in
     `_report_table.html` with `{% blocktranslate %}`.
   - chart dataset labels: either translate at build time with `gettext` **and**
     key by language, or return a `label_key` and let `chart-loaders.js` map via
     the JS catalog.

**Logic must not depend on translated labels.** In `dashboard/views.py`:

```python
UTILIZATION_BANDS = (('Low', 0.0, 30.0), ('Medium', ...), ('High', ...))
...
low_util = next((b for b in usable_util if b['label'] == 'Low'), None)
...
if band['label'] != '>100%'
```

If these labels are translated, the comparisons silently break. Refactor to
`{'key': 'low', 'label': _('Low'), ...}` and compare on `key`.

### 5.3 Custom filters — English string surgery

`dashboard/templatetags/gpu_filters.py`:

- `last_seen_short()` calls `timesince()` (which already returns **localized**
  words) and then does `ts.replace('days','d')` on English words. In `pl/de/ru`
  the replacements do not match, leaving long localized strings in a narrow table
  cell. Rewrite with `gettext`/`ngettext` or use Django's `timesince`/`timeuntil`
  filters directly and accept longer text, or format durations yourself with
  translated unit abbreviations (`_('%(n)sd')`).
- `time_since()` builds `f'{days}d'` — unit letters `d/h/m` differ in Polish
  (`d`/`g`/`min`) and Russian (`д`/`ч`/`м`). Use translated unit strings.
- Returns `'Never'` → `gettext('Never')`. `'—'` stays.
- `gpu_compact_summary_json` `?`/`...` — symbols, keep.

### 5.4 Models, choices, audit

- `Rig.Status` labels: templates hardcode `Online/Stale/Offline` in
  `_rig_status_badge.html` and `_rig_table.html`; translate there. Optionally
  wrap `TextChoices` labels in `_()` (helps admin and `get_status_display`).
- `Rig.name` default `'Unnamed Rig'` and `metrics_app/views.py` ingest
  `'Unnamed Rig'` fallback: this is **stored data**, created in whatever language
  the request happened to use (agent requests have no language). Use
  `gettext_lazy('Unnamed Rig')` for the DB default only if you accept names
  frozen in creation language; otherwise keep English as a neutral default and
  document it. Recommendation: keep neutral English for stored names.
- Audit log action codes stay stable (`rig.deleted`, …) — do **not** translate
  DB values. Only `_log_description.html` strings are translated.
- `_log_description.html` fallback branch prints `{{ log.action }}` and
  `attempted_action` raw codes — leave as codes or map to labels.

### 5.5 API responses — deliberately not translated

- `/api/v1/ingest/` responses (`Expected JSON object`, `Missing rig_uuid`,
  `Timestamp too old`, …) are consumed by the agent and should stay English
  (machine-facing, log-stable). State this explicitly in the plan so nobody
  "helpfully" wraps them.
- `/api/v1/rigs/<uuid>/chart-data/` is browser-facing. Its error messages
  (`Invalid chart range.`, …) are shown to users. Recommendation: keep messages
  English but add a stable `code` field, and translate in `chart-runtime.js` from
  the JS catalog; or translate server-side and add language to the cache key.
- Health endpoint: English, not user-facing.

## 6. JavaScript changes

### 6.1 Strings

Add a localized JS catalog using Django's built-in view:

```python
# gpu_monitor/urls.py
from django.views.i18n import JavaScriptCatalog
path('jsi18n/', JavaScriptCatalog.as_view(packages=['dashboard']), name='javascript-catalog')
```

In `base.html` (before page scripts): `<script src="{% url 'javascript-catalog' %}"></script>`.
Then in JS replace literals with `gettext('...')` / `ngettext('...', '...', n)`.

Files/strings to convert:

- `app-base.js`: `'Loaded @ ...'`, `'Refreshed @ ...'`, `'Show emails'`/`'Hide emails'`
  (also the toggle function rewrites button text — use two translated constants),
  `'Loading...'` if present.
- `chart-runtime.js`: `'Loading chart data...'`, `'Loading ' + name`, `'Unable to load chart data.'`,
  `'Unsupported chart range:'` (parts), `'Charts not loaded'` if set from JS — check
  `rig-detail.js` for status texts.
- `chart-loaders.js`: `'No data available for this period.'`, `'Unnamed series'`,
  `'Chart loading failed:'`.
- `chart-base.js`: legend labels `'Active job'` / `'No active job'`.
- `chart-registry.js` / `chart-loaders.js`: axis titles/units if hardcoded
  (verify `%`, `°C`, `W`, `MHz` — units are symbols, keep; words translate).

The chart cards' `<h3>` titles and `chart-timeframe-label` are server-rendered
(translated via templates). The `chart-timeframe-label` is updated by JS from the
range buttons (`24h/7d/30d`) — numeric, no translation needed, but verify.

### 6.2 Numbers, dates, `lang`

- JS uses `toFixed()` and `.toLocaleString()` is **not** used anywhere (checked).
  Chart values are numeric JSON, so `DECIMAL_SEPARATOR` does not affect charts.
  If visible JS-formatted numbers are added later, use `Intl.NumberFormat` with
  `document.documentElement.lang`.
- `app-base.js` clock uses local browser time `HH:MM:SS` — acceptable; keep
  numeric. The server renders UTC in tables; do not mix silently.
- `chart-data` labels are built server-side with `strftime('%m-%d %H:%M')`
  (locale-neutral). If localized axis dates are wanted, use Django
  `formats.date_format()` with the active locale (and key the cache by language).

## 7. Translation workflow and tooling

1. Install gettext locally: `sudo apt install gettext` (`msgfmt`, `msgmerge`,
   `xgettext` are currently missing).
2. Create message catalogs from `gpu_monitor/`:

   ```bash
   cd gpu_monitor
   /opt/gpu_monitor/venv/bin/django-admin makemessages -l pl -l de -l ru
   /opt/gpu_monitor/venv/bin/django-admin makemessages -d djangojs -l pl -l de -l ru
   ```

   With `LOCALE_PATHS = [BASE_DIR / 'locale']`, files land in
   `gpu_monitor/locale/<lang>/LC_MESSAGES/django.po` and `djangojs.po`.
   `makemessages` scans templates under `templates/` and app templates
   (`vast_ai/templates`), Python files, and JS only if `-d djangojs` is used.
3. Translate `.po` (manually, or with `django-rosetta` in admin if added).
4. Compile: `django-admin compilemessages` → `django.mo`.
5. **Git/deploy**: `.gitignore` currently ignores `*.mo`/`*.pot`.
   - Recommended: commit `*.mo` (remove `*.mo` from `.gitignore`, keep `*.pot`
     ignored) so production needs no gettext and the deploy is a plain sync.
   - Alternative: keep `.mo` ignored and compile during deploy on a machine with
     gettext. Pick one and document it in `docs/DEPLOYMENT_GUIDE.md`.
6. **Deploy script**: `scripts/sync_to_opt.sh` must sync
   `gpu_monitor/locale/` → `/opt/gpu_monitor/locale/` (add a Step 2c next to
   templates/static) and fix permissions for `.po`/`.mo`. Without this, the
   server keeps running English after a deploy.
7. Add `django-rosetta` only if non-developers will translate; register in
   `INSTALLED_APPS` + `urls.py` (staff-only, never public). Not needed for the
   first iteration.

## 8. Phased implementation (proposed commits)

**Phase 0 — infrastructure (no visible text changes)**
- Settings: `LANGUAGES`, `LOCALE_PATHS`, `LocaleMiddleware`, `LANGUAGE_CODE='en'`.
- `urls.py`: include `django.conf.urls.i18n` (`setlang`) + `JavaScriptCatalog`.
- `locale/` tree + `makemessages`/`compilemessages` produces empty catalogs for
  `pl/de/ru`; commit them.
- `.gitignore` decision + `sync_to_opt.sh` locale sync.
- `accounts/checks.py`: i18n configuration checks (defense pattern).
- Tests: `manage.py check` passes; language switch sets cookie; no text changed.

**Phase 1 — shared shell and auth**
- `base.html` (`lang`, nav, footer, language selector), `login/register/profile`,
  `password_reset*` (email + subject), `accounts/*`, `audit/*`, `tags`,
  `admin_transfer_keys`.
- `accounts/views.py` messages + `User.language` field + middleware (or defer the
  field to Phase 3 and start cookie-only).
- This phase covers the highest-traffic, short-string templates.

**Phase 2 — dashboard**
- `rig_list.html`, `_rig_table.html`, `_rig_status_badge.html`, `_rig_tags.html`,
  `_rig_name.html`, `rig_detail.html`, `_metrics_cards.html`.
- `dashboard/views.py` messages, `rate_limit`, cached `gpu_robust_stats` labels
  and `reason` codes, `UTILIZATION_BANDS` key/label split, cache-key language.
- `gpu_filters.py` duration formatting.
- `add_rig.html` (prose only; keep shell commands, paths, URLs, JSON samples
  untranslated).

**Phase 3 — report + charts**
- `_report_table.html` (~149 strings + 115 tooltips) — the largest single file;
  split into 2–3 commits (GPU sections, CPU/memory/disk/network, system).
- `metrics_app/views.py` chart dataset labels + `_safe_gpu_label` + cache key
  language + error `code` fields.
- `static/js/*.js` via `JavaScriptCatalog`.
- `gpu_filters.py: last_seen_short` used by many views — verify both fleet and
  rig detail.

**Phase 4 — Vast.ai + polish**
- `vast_ai/report.html` (133 strings), `vast_ai/views.py` `report_error` messages
  (prefer codes + template `blocktranslate` rather than passing English prose in
  context), `vast_ai/services/reporting.py` labels (`GPU Earnings`, …) and
  `Invalid date`.
- `accounts/admin.py`, admin site labels, remaining `verbose_name`s.
- Optional: `USE_THOUSAND_SEPARATOR`, localized date filters, user timezone.

Do not mix phases in one commit; each phase should be independently reviewable
and testable with `manage.py check` + a smoke test in all four languages.

## 9. Testing

- `manage.py check` — new i18n checks pass.
- Manual matrix: log in as a user, switch `pl → de → ru → en`, verify:
  nav/labels, flash messages after each `messages.*` action, rig list + filters,
  rig detail tabs, chart loading states and legends, report table tooltips,
  audit descriptions, tags/API keys pages, password reset email subject and body.
- Automated (optional but recommended):
  - `translation.override('pl')` unit tests for view messages.
  - `assertContains(response, 'Fleet')` style assertions are language-fragile —
    test message keys/status codes instead.
  - A test asserting every `LANGUAGES` code has a `django.mo` and a `djangojs.mo`.
  - Regression test for cache isolation: same report/chart URL requested under
    `pl` and `en` returns different labels (would fail today without the
    language cache key).
- `msgfmt --check` on all `.po` files (fails on format-placeholder mismatches —
  important for `%(name)s` and plural forms).

## 10. Risks and pitfalls (specific to this codebase)

1. **Cached translated strings** (`report_*`, `chart_*`) leak across users and
   languages unless the language is in the key. Highest-risk bug.
2. **Translated labels used as logic keys** (`'Low'`, `'>100%'`, `gpu_robust_metric_labels`)
   would break report calculations silently.
3. **`last_seen_short`** rewrites English `timesince` words — silently produces
   untranslated/long output in pl/de/ru.
4. **Plural forms** — `|pluralize` only supports 2 forms; pl/ru need 3.
5. **Fragmented sentences** in `_log_description.html` cannot be reordered by
   translators → write whole-sentence msgids.
6. **Long instructions** in `add_rig.html` contain shell commands and paths that
   must stay byte-identical; translate prose only, keep `<code>` blocks untouched.
7. **HTMX partials**: partial templates (`_metrics_cards.html`, `_rig_table.html`,
   `_rig_status_badge.html`, `_report_table.html`, `_key_row.html`) are rendered
   by separate requests and must `{% load i18n %}` themselves. HTMX sends the
   `django_language` cookie, so `LocaleMiddleware` resolves the same language —
   verify with a POST/GET test.
8. **`django.mo` not synced** by `sync_to_opt.sh` today → deploy stays English.
9. **`{% extends %}` doesn't inherit `load i18n`** — child templates need it.
10. **`gettext_lazy` vs `gettext`**: lazy objects in dict/list comparisons and
    JSON responses serialize as `__proxy__`; use eager `gettext` for values put
    into chart JSON/context that is read immediately, lazy only for model/module
    constants.
11. **Brand strings** ("GPU Rig Monitor", "Vast.ai", "GitHub") should stay
    untranslated — add a translator comment `{# Translators: brand name #}` or
    leave outside `{% translate %}`.
12. **Django 6**: `USE_L10N` no longer exists; `blocktrans` is a legacy alias —
    use `blocktranslate`. Confirm `msgfmt` accepts the plural forms generated by
    `blocktranslate count` for pl/ru (3 forms).

## 11. Effort estimate (rough)

| Phase | Scope | Estimate |
|---|---|---|
| 0 | Settings, URLs, locale tree, checks, deploy | 0.5–1 day |
| 1 | Shell + auth + audit (~120 strings) | 1–1.5 days |
| 2 | Dashboard + JS catalog (~250 strings) | 2–3 days |
| 3 | Report table + chart labels (~300 strings) | 2–3 days |
| 4 | Vast.ai + polish (~150 strings) | 1–2 days |
| Translations | pl/de/ru review by native speakers (880 strings) | external, 2–4 days |

The translation itself is the long pole; code changes are mechanical after
Phase 0. `django-rosetta` becomes worthwhile once the `.po` files exist.

## 12. Branch

`plan/i18n-localization` (this document). Implementation should start from a
fresh `feat/i18n-localization` branch off `main` after this plan is approved.
