# Plan: Localization (i18n) — Polish, German, Russian, English

Status: planning only (no code changes yet).
Revision 2 — simplified for the **minimal-change approach**: no cache-key changes,
no schema change, no URL change, no new dependency.
Target languages: `pl`, `de`, `ru`, with `en` as the source language and fallback.

## 1. Short answer: which library?

**Django's built-in i18n framework** (GNU gettext). Nothing else is required:

- `django.utils.translation` (`gettext`, `gettext_lazy`, `ngettext`)
- `{% load i18n %}` template tags (`{% translate %}`, `{% blocktranslate %}`,
  `{% blocktranslate count %}`)
- `LocaleMiddleware` + `django.views.i18n.set_language`
- `django.views.i18n.JavaScriptCatalog` for strings in `static/js/*.js`

Django 6.1.1 (installed in `/opt/gpu_monitor/venv`) already ships compiled
`pl`/`de`/`ru` catalogs for Django's own messages (auth, admin, forms), so
framework UI is localized for free once a language is activated.

Not used: `django-rosetta` (optional later, for a browser translation UI),
`django-modeltranslation`, `django-parler`, `django-statici18n`, Babel. Rig
names, tag names and emails are user data and are not translated.

## 2. Minimal-change decisions

| # | Decision | Why |
|---|---|---|
| 1 | **Cookie-based language** (`django_language`), no `i18n_patterns` | No URL changes; existing hardcoded paths and JS keep working |
| 2 | **No `User.language` field, no migration, no new middleware** | Cookie is enough; a language picked once stays in the browser |
| 3 | **No language in cache keys** | Switching language is rare; staleness is bounded to 55s (section 5) |
| 4 | **No new dependencies** | Built-in i18n + built-in JS catalog |
| 5 | **One template per page, no per-language template copies** | Translations live in `.po` files (section 3) |
| 6 | **English stays the source language**; `en` has no catalog | Untranslated/missing strings fall back to English automatically |
| 7 | **No DB changes** | Nothing is stored per language except the language code in a cookie |
| 8 | **Agent/API responses stay English** | `/api/v1/ingest/` and `/api/v1/health/` are machine-facing |

Total new files: `locale/` catalogs. Total new code: settings lines, 2 URL
entries, a language `<form>`, and `{% translate %}`/`gettext` wrappers.

## 3. How different language versions are stored

### 3.1 What is stored where

| Artifact | Location | Format | Edited by |
|---|---|---|---|
| Source strings (English) | inline in templates, Python, JS | `{% translate "Fleet" %}`, `_("Fleet")`, `gettext("Fleet")` | developers |
| Polish catalog | `gpu_monitor/locale/pl/LC_MESSAGES/django.po` | text (msgid → msgstr) | translators |
| German catalog | `gpu_monitor/locale/de/LC_MESSAGES/django.po` | text | translators |
| Russian catalog | `gpu_monitor/locale/ru/LC_MESSAGES/django.po` | text | translators |
| Compiled catalogs | same folders, `django.mo` | binary | `compilemessages` |
| JS catalogs | `gpu_monitor/locale/<lang>/LC_MESSAGES/djangojs.po` + `.mo` | text + binary | same workflow |
| Active language for a request | browser cookie `django_language` (value: `pl`/`de`/`ru`/`en`) | — | `set_language` view |
| English "version" | none | msgid is used when there is no catalog entry | — |
| Database | **nothing added** | — | — |

There are **no duplicate templates, no per-language URLs, no database rows and
no JSON translation files**. A template is written once in English with tags;
`makemessages` extracts the English strings into each `.po`; at request time
Django looks up the active language's catalog and substitutes `msgstr`.

### 3.2 Directory layout

```
gpu_monitor/
├── locale/
│   ├── pl/LC_MESSAGES/django.po
│   ├── pl/LC_MESSAGES/django.mo
│   ├── pl/LC_MESSAGES/djangojs.po
│   ├── pl/LC_MESSAGES/djangojs.mo
│   ├── de/LC_MESSAGES/…
│   └── ru/LC_MESSAGES/…
├── templates/…            # unchanged, one copy, English source text
├── static/js/…            # unchanged, gettext('…') calls
└── gpu_monitor/settings.py
```

`LOCALE_PATHS = [BASE_DIR / 'locale']` makes Django find this project-level
catalog. No per-app `locale/` directories are needed; app templates
(`vast_ai/templates/…`) are scanned by `makemessages` from the project root and
their strings go into the same project catalog.

### 3.3 What a catalog looks like

`django.po` is a plain-text file. English source text **is the key** (there are
no synthetic IDs to invent or maintain):

```po
# Polish catalog
msgid ""
msgstr ""
"Language: pl\n"
"Content-Type: text/plain; charset=UTF-8\n"
"Plural-Forms: nplurals=3; plural=(n==1 ? 0 : n%10>=2 && n%10<=4 && "
"(n%100<10 || n%100>=20) ? 1 : 2);\n"

msgid "Fleet Overview"
msgstr "Przegląd flot"

msgid "GPU Temperature"
msgstr "Temperatura GPU"

# Translators: short day unit in relative timestamps
msgid "d"
msgstr "d"

msgid "Rename rig"
msgstr "Zmień nazwę riga"
```

Richer forms:

```po
# Named placeholder — translator must keep %(name)s
msgid "Key \"%(name)s\" revoked"
msgstr "Klucz \"%(name)s\" unieważniony"

# Plural forms (blocktranslate count) — Polish: 3 forms
msgid "%(counter)s rig"
msgid_plural "%(counter)s rigs"
msgstr[0] "%(counter)s rig"
msgstr[1] "%(counter)s rigi"
msgstr[2] "%(counter)s rigów"

# Same English string with two meanings gets a context prefix
msgctxt "status badge"
msgid "Stale"
msgstr "Nieaktualny"
```

Notes:

- `msgstr ""` (empty) or a `#, fuzzy` entry means **untranslated** → the
  English `msgid` is shown. Nothing breaks if a translation is missing.
- Placeholders (`%(name)s`, `%(counter)s`) and HTML-free text are generated from
  `{% blocktranslate %}`. Translators may reorder words around placeholders.
- Translator comments (`# Translators: …`) are preserved by `makemessages`.
- `Plural-Forms` header is written automatically per language by
  `makemessages`; Polish and Russian get `nplurals=3`, German `nplurals=2`.

### 3.4 How it works at runtime

1. Request arrives → `LocaleMiddleware` calls `get_language_from_request()`:
   cookie `django_language` decides the language (no cookie → `Accept-Language`
   header → `LANGUAGE_CODE`).
2. Django activates that language for the request.
3. `{% translate %}` / `gettext()` look up `msgid` in the active language's
   compiled `django.mo`; on a miss the English `msgid` is returned.
4. The compiled `.mo` is tiny (tens of KB) and cached in process memory after
   first use; lookups are plain dict reads. No per-request file I/O.
5. HTMX partial requests and the chart-data JSON request also carry the cookie,
   so partials and chart labels are rendered in the same language.
6. English requires no catalog at all — activating `en` simply returns `msgid`s.

`.po` is the human-editable source of truth; `.mo` is the binary Django reads.
`msgfmt`/`compilemessages` is only needed when translating, never at request
time.

### 3.5 Creating and updating catalogs

```bash
# one-time prerequisite on the machine that runs extraction/compilation
sudo apt install gettext

cd /home/qrv/workspace/GPU-Rig-Monitoring-Platform/gpu_monitor

# extract/refresh English msgids into all three catalogs (templates + Python)
/opt/gpu_monitor/venv/bin/django-admin makemessages -l pl -l de -l ru

# extract JS strings (gettext('…') in static/js/*.js)
/opt/gpu_monitor/venv/bin/django-admin makemessages -d djangojs -l pl -l de -l ru

# after editing .po files: compile .mo
/opt/gpu_monitor/venv/bin/django-admin compilemessages

# sanity check: placeholder and plural-form errors fail the build
msgfmt --check -o /dev/null locale/pl/LC_MESSAGES/django.po
```

When English source text changes later, re-running `makemessages` merges old
translations and marks changed entries `#, fuzzy`; they fall back to English
until updated. This is the standard maintenance loop — no other tooling.

### 3.6 Version control and deployment

- Commit `django.po`/`djangojs.po` (text, diffable, reviewable).
- `.gitignore` currently ignores `*.mo` and `*.pot`.
  **Recommendation: commit `*.mo` too** (remove `*.mo` from `.gitignore`) so the
  server needs no `gettext` and the deploy is a plain file sync. `*.pot` stays
  ignored.
- `scripts/sync_to_opt.sh` must copy `gpu_monitor/locale/` to
  `/opt/gpu_monitor/locale/` (add a step next to the templates/static sync).
  Without this the deployed server has no catalogs and stays English.

### 3.7 Where the user's choice is stored

- **Cookie `django_language`** (value only, e.g. `pl`) — set by `set_language`.
- Default `LANGUAGE_COOKIE_AGE` is `None`, which makes it a browser-session
  cookie (lost when the browser closes). Set
  `LANGUAGE_COOKIE_AGE = 365 * 24 * 60 * 60` so the choice survives browser
  restarts, which matches "pick once, use forever".
- Optional later: `User.language` field (a 10-char code) + 6-line middleware.
  Additive; not part of the minimal scope. Cross-device sync is the only thing
  it adds, at the cost of a migration.

## 4. Compatibility of the minimal approach with the URL strategy

The minimal approach **is** the cookie/session URL strategy — they are the same
design, not two designs being combined. So: fully compatible, by construction.

What "minimal" requires, and what it avoids:

- **No URL changes.** `gpu_monitor/urls.py` gains only:
  `path('i18n/', include('django.conf.urls.i18n'))` (for `set_language`) and
  `path('jsi18n/', JavaScriptCatalog.as_view(), name='javascript-catalog')`.
  All existing routes and `{% url %}` calls are untouched.
- **Existing hardcoded paths keep working.** Cookie language has no URL prefix,
  so these stay valid without refactoring:
  - `settings.py`: `LOGIN_URL`, `LOGIN_REDIRECT_URL`, `LOGOUT_REDIRECT_URL`
  - `accounts/urls.py`: `success_url='/accounts/password-reset/done/'` and
    `success_url='/accounts/reset/done/'`
  - `dashboard/views.py`: `response['HX-Redirect'] = '/dashboard/rigs/'`
  - `static/js/chart-base.js`: `'/api/v1/rigs/' + uuid + '/chart-data/?'`
  With `i18n_patterns` every one of these would need `reverse()` or manual
  prefix handling — that is the architecture change this plan avoids.
- **HTMX and JSON endpoints.** The language travels in the cookie, so
  `/dashboard/rigs/<uuid>/metrics/`, `.../report/`, and the chart-data API
  respond in the user's language without prefixed URLs.
- **Agent endpoints.** `/api/v1/ingest/` and `/api/v1/health/` are untouched and
  remain English (they have no session/cookie and must not change behaviour).
- **Flow.** User picks a language → `POST /i18n/` (`set_language`) sets
  `django_language` and redirects back (`next` field) → every later request,
  including HTMX polls and chart calls, is localized.
- **First visit without a cookie.** `LocaleMiddleware` falls back to the
  browser's `Accept-Language` header, then to `LANGUAGE_CODE`. So a first-time
  visitor with a Polish browser already sees Polish before touching the selector
  — normally desired, but note it: defaulting strictly to English would require
  a custom middleware (not minimal).
- **If `User.language` is added later**, it is additive: one field, one
  migration, one small middleware after `AuthenticationMiddleware`. URLs, views,
  templates and caches do not change again.

Settings needed (exact):

```python
LANGUAGE_CODE = 'en'
LANGUAGES = [
    ('en', 'English'),
    ('pl', 'Polski'),
    ('de', 'Deutsch'),
    ('ru', 'Русский'),
]
LOCALE_PATHS = [BASE_DIR / 'locale']
LANGUAGE_COOKIE_AGE = 365 * 24 * 60 * 60

MIDDLEWARE = [
    ...
    'django.contrib.sessions.middleware.SessionMiddleware',
    'django.middleware.locale.LocaleMiddleware',   # after Session, before Common
    'django.middleware.common.CommonMiddleware',
    ...
]
```

Language names are native literals (`Polski`, `Deutsch`, …), not translated —
each language is always listed in its own language. `LocaleMiddleware` must be
after `SessionMiddleware` and before `CommonMiddleware`.

## 5. Caches and language

### 5.1 The cache inventory

| Cache | TTL | Contains user-visible text? |
|---|---|---|
| `rig_light_{uuid}` (`dashboard/views.py`) | 30s | no — status, last_seen, JSON lists |
| `lsnap_{uuid}` (`dashboard/views.py`) | 50s | no — `LatestSnapshot` ORM object |
| `report_{uuid}_{range_hours}` (`dashboard/views.py`) | 55s | **yes** — `gpu_robust_stats[*].label`, conditional-temperature `reason` text |
| `chart_{uuid}_{version}_{metric}_…` (`metrics_app/views.py`) | 55s | **yes** — JSON dataset labels (`Memory Used`, `Uptime (days)`, `Errors/min`, `Active Job`, `Read MB`, …) |
| `chart_v_{uuid}`, rate-limit timestamps | short | no |

### 5.2 Decision: no language in cache keys

No change to any cache key, no `get_language()` in cache code, no per-language
cache. Translated strings are produced when the cached value is built and stay
in that language until the entry expires.

Consequences, exactly:

- **Worst-case staleness = 55 seconds.** Both text-bearing caches have a 55s TTL
  and are rebuilt on the next request after expiry. Data (numbers, timestamps,
  series) is language-neutral and unaffected.
- **Switching language.** The `set_language` redirect reloads the page; charts
  and report are fetched again. If an entry from the previous 55s exists (the
  user's own or another user's), a few labels can appear in the old language
  for that one load, then self-heal. The surrounding page, nav, headings and
  messages are correct immediately.
- **Not a correctness issue.** After the fix in 7.2, no logic depends on
  translated labels; cached numbers are unchanged. The only effect is visual
  language mixing on labels, bounded to 55s.
- **Multi-user case.** Two users on different languages viewing the same rig
  within 55s of each other can briefly see each other's label language. With a
  typical small team this is rare, and it expires in under a minute.
- **Why it cannot degenerate into "always mixed".** Report/chart data is only
  requested when a tab is opened or a chart range is changed, not on the 15–30s
  polling loop (that loop hits `htmx_metrics`/`htmx_rig_status`, which have no
  cached text). So caches are not continuously rewritten; after expiry the next
  request by the user rebuilds them in the user's language.
- **Per-process note.** `LocMemCache` is per worker, so multiple workers already
  have independent caches; the 55s bound applies per worker.

### 5.3 Does ignoring cache between languages work?

**Yes, for this application as it stands**, under three conditions, all of which
this plan satisfies:

1. Cached payloads contain only *labels/prose*, never values used for
   calculations or template conditions (`band.label` stays an untranslated key —
   see 7.2).
2. Cache TTLs stay short (55s today). If a long-TTL cache (minutes/hours) or
   full-page/nginx caching is added later, this assumption ends.
3. The UI stays single-language-per-request (no per-user cached HTML fragments
   with different languages in the same response).

If any of those change, the escape hatch is two lines and does not affect the
rest of the design: add `get_language()` to the `report_…` key in
`htmx_report_data` and to `cache_key` in `ChartDataView`. Nothing else needs to
change. Documented here so the option exists, not because it is needed now.

## 6. What must change (overview)

1. **Settings**: section 4 block (LANGUAGES, LOCALE_PATHS, LocaleMiddleware,
   cookie age, LANGUAGE_CODE).
2. **URLs**: 2 entries (i18n include, JavaScriptCatalog).
3. **Templates** (29 files, ~695 text nodes + ~185 attributes): `{% load i18n %}`,
   `{% translate %}` / `{% blocktranslate %}`, `<html lang>`, language form in
   `base.html`; chart titles via `{% translate … as var %}`.
4. **Python**: wrap ~43 `messages.*` strings (`accounts/views.py`), rate-limit
   text (`dashboard/views.py`), chart labels (`metrics_app/views.py`), Vast.ai
   error strings (`vast_ai/views.py`), admin messages. f-strings become
   `_('… %(name)s') % {...}`.
5. **Filters**: `gpu_filters.py` unit strings and `'Never'` (section 7.3).
6. **JS**: 4 files, `gettext('…')` + the catalog `<script>` tag.
7. **Locale files**: `locale/{pl,de,ru}/LC_MESSAGES/*.po|.mo`.
8. **Deploy**: sync `locale/` in `scripts/sync_to_opt.sh`; commit `.mo`
   (`.gitignore` change).

No `{% blocktranslate %}` on brand names ("GPU Rig Monitor", "Vast.ai",
"GitHub"); shell commands in `add_rig.html`; or API messages.

## 7. The six traps — minimal fixes

### 7.1 Cache language mixing — *not handled (deliberate)*

See section 5. No code change. Accept ≤55s of old-language labels on a
language switch or cross-user overlap; page chrome, headings, nav and messages
are always correct immediately.

### 7.2 Translated labels used as logic keys

**What breaks:** `UTILIZATION_BANDS` labels (`'Low'`, `'Medium'`, `'High'`) are
compared in `dashboard/views.py` (lines 1367–1369) and in
`templates/dashboard/_report_table.html` (line 310) to pick ranges/summaries;
`'>100%'` is also a label. Translating `label` silently breaks those
comparisons. `gpu_robust_metric_labels` (view, lines 1189–1198) is display-only.

**Least-change fix:** keep `label` as a stable English key; add a translated
`display_label` for rendering.

```python
# dashboard/views.py — module level, next to UTILIZATION_BANDS
# gettext_lazy is required at module level: eager gettext here would freeze
# English at import time, before any request language is activated.
UTILIZATION_BAND_LABELS = {
    'Low': gettext_lazy('Low'),
    'Medium': gettext_lazy('Medium'),
    'High': gettext_lazy('High'),
}

# in summarize_conditional_band(), when building the band dict:
'display_label': UTILIZATION_BAND_LABELS.get(label, label),
```

Template: `{{ band.display_label }}` in the two band tables; all `{% if
band.label == "Low" %}` / `">100%"` comparisons stay unchanged. `%`-range band
labels fall back to the numeric label (not translated, correct).

For `gpu_robust_metric_labels`, wrap each label in `_()` directly (it is
display-only, stored in the 55s cache as translated text — section 5):

```python
'gpu_util_pct': (_('Core Utilization'), '%'),
'gpu_temp_c': (_('Temperature'), '°C'),
...
```

`low_power_band_label` / `high_power_band_label` in the summary sentence are
power-band labels (numeric ranges), so they need no translation.

### 7.3 `last_seen_short` does English word surgery

**What breaks:** `gpu_filters.py:last_seen_short()` calls `timesince()` (already
localized) and then `.replace('days', 'd')`, `.replace('hours', 'h')`, … plus a
regex on `[dhm]`. In `pl`/`de`/`ru` the word replacements never match, so cells
show long localized strings instead of the compact `2d, 3h` format. It also
returns `'Never'`.

**Least-change fix:** stop parsing `timesince`; format from `diff_s` with
translated unit abbreviations, same output shape as today:

```python
# module level in gpu_filters.py (extracted with translator comments)
# gettext_lazy: module constants must resolve per request, not at import time.
# Translators: day abbreviation in relative times
_DAYS = gettext_lazy('d')
# Translators: hour abbreviation in relative times
_HOURS = gettext_lazy('h')
# Translators: minute abbreviation in relative times
_MINUTES = gettext_lazy('m')
# Translators: second abbreviation in relative times
_SECONDS = gettext_lazy('s')

@register.filter
def last_seen_short(value):
    if not value:
        return _('Never')
    ...
    if diff_s < 60:
        return f'{diff_s}{_SECONDS}'
    if diff_s >= 7 * 86400:
        return f'{diff_s // 86400}{_DAYS}'
    days, rem = divmod(diff_s, 86400)
    hours, rem = divmod(rem, 3600)
    minutes = rem // 60
    parts = []
    if days:
        parts.append(f'{days}{_DAYS}')
    if hours:
        parts.append(f'{hours}{_HOURS}')
    if minutes and not days:
        parts.append(f'{minutes}{_MINUTES}')
    return ', '.join(parts) if parts else f'0{_SECONDS}'
```

`time_since()` has the same hardcoded `d`/`h`/`m`; apply the same constants.
`'—'`, `'Never'` else branches stay; `gpu_compact_summary_json` symbols (`×`,
`+ ...`) stay.

### 7.4 Plurals (Polish/Russian have 3 forms)

**What breaks:** `{{ n }} rig{{ n|pluralize }}` supports 2 forms only; pl/ru need
3 (`1 rig`, `2–4 rigi`, `5+ rigów`).

**Least-change fix:** template-only, `{% blocktranslate count %}`:

```django
{% blocktranslate count counter=total_count trimmed %}
One rig
{% plural %}
{{ counter }} rigs
{% endblocktranslate %}
```

One `ngettext()` in Python where a count is formatted server-side. Sites:
`rig_list.html` (total/online/stale/offline counts can use plain translated
status words + count), `rig_detail.html` (`state changes`, `errors`),
`accounts/_key_row.html`, `accounts/api_keys.html`,
`accounts/admin_transfer_keys.html`, `accounts/tags.html` (`rig` counts),
`audit/_log_description.html` (`rigs affected`), `_metrics_cards.html`
(`Top Processes (N total)`, Docker `(N)`), `_report_table.html` (`samples
used/excluded`), `vast_ai/report.html` (`Last N days`, `Daily Earnings (N days)`).
`{% blocktranslate count %}` needs no locale file to keep working — untranslated
output is the English singular/plural.

### 7.5 Sentences split around HTML / across lines

**What breaks:** `templates/audit/_log_description.html` builds sentences from
fragments separated by `<strong>` tags:

```django
Transferred API key {% audit_target_name log as target_name %}
<strong>"{{ target_name }}"</strong>
from <strong>{{ from_email }}</strong> to <strong>{{ to_email }}</strong>
```

German/Russian/Polish word order differs; fragment-by-fragment translation
produces broken grammar.

**Least-change fix:** each branch becomes **one** `{% blocktranslate %}` with
named placeholders; drop the inner `<strong>` emphasis where it would split the
sentence (or wrap the whole line in a styled span):

```django
{% blocktranslate with name=target_name from_email=log.metadata_json.from_user_email to_email=log.metadata_json.to_user_email trimmed %}
Transferred API key "{{ name }}" from {{ from_email }} to {{ to_email }}
{% endblocktranslate %}
```

Same for `tag.added` / `tag.removed`, `rig.renamed`, `apikey.transferred`, and
the fallback `attempted_action`. Action codes (`rig.deleted`, …) stay as stored
identifiers and are not translated.

### 7.6 `add_rig.html` mixes prose with commands

**What breaks:** 87 strings of instructions interleaved with shell commands,
paths, URLs and JSON log samples. Translating whole blocks would alter commands
and break copy-paste.

**Least-change fix:** wrap only `<p>`, `<h3>`, list items and hint text in
`{% blocktranslate %}`; leave every `<pre><code>…</code></pre>` block, path,
URL, config key and sample output byte-identical. Where a sentence contains an
inline `<code>` path, use a placeholder or split the sentence around the code
element (or keep the path untranslated as a literal). Buttons/labels
(`Optional`, `Next Steps`, `Fleet Overview`) use `{% translate %}`.

### 7.7 Other small items (not one of the six, but in scope)

- **Dates:** `_report_table.html` `|date:"M d, Y H:i:s"` → `|date:"SHORT_DATETIME_FORMAT"`
  so month names are localized. `|date:"Y-m-d H:i"` stays numeric.
- **Chart titles:** `{% translate "GPU Temperature" as t %}` then
  `{% include … with title=t %}` (29 cards in `rig_detail.html`).
- **JS catalog:** add the `<script src="{% url 'javascript-catalog' %}">` tag to
  `base.html` before page scripts; convert the literals in `app-base.js`,
  `chart-runtime.js`, `chart-loaders.js`, `chart-base.js` to `gettext('…')`.
  `JavaScriptCatalog` reads `djangojs.mo` from `LOCALE_PATHS` (verified).
- **`Rig.name` default `'Unnamed Rig'`** and the ingest fallback create stored
  data — keep English as a neutral default (do not translate stored names).
- **`Rig.Status` labels** are hardcoded in `_rig_status_badge.html` and
  `_rig_table.html` → translate there (no model change needed).

## 8. Settings, URLs, templates: exact minimal shape

```python
# gpu_monitor/gpu_monitor/settings.py
LANGUAGE_CODE = 'en'
LANGUAGES = [('en', 'English'), ('pl', 'Polski'), ('de', 'Deutsch'), ('ru', 'Русский')]
LOCALE_PATHS = [BASE_DIR / 'locale']
LANGUAGE_COOKIE_AGE = 365 * 24 * 60 * 60
MIDDLEWARE = [..., 'django.contrib.sessions.middleware.SessionMiddleware',
              'django.middleware.locale.LocaleMiddleware',
              'django.middleware.common.CommonMiddleware', ...]
```

```python
# gpu_monitor/gpu_monitor/urls.py
from django.urls import include, path
from django.views.i18n import JavaScriptCatalog

urlpatterns = [
    *existing,
    path('i18n/', include('django.conf.urls.i18n')),
    path('jsi18n/', JavaScriptCatalog.as_view(), name='javascript-catalog'),
]
```

```django
{# base.html #}
{% load i18n %}
{% get_current_language as LANGUAGE_CODE %}
<html lang="{{ LANGUAGE_CODE }}">

<form action="{% url 'set_language' %}" method="post" class="…">
  {% csrf_token %}
  <input type="hidden" name="next" value="{{ request.get_full_path }}">
  <select name="language" onchange="this.form.submit()">
    {% get_current_language as CURRENT %}
    {% get_available_languages as LANGS %}
    {% for code, name in LANGS %}
      <option value="{{ code }}"{% if code == CURRENT %} selected{% endif %}>{{ name }}</option>
    {% endfor %}
  </select>
</form>
```

## 9. Phased implementation

**Phase 0 — infrastructure (no visible text change)**
- Settings block, 2 URL entries, `locale/` created with empty `pl`/`de`/`ru`
  catalogs (`.po` + `.mo`), `LANGUAGE_COOKIE_AGE`.
- `.gitignore` (`*.mo` decision) and `scripts/sync_to_opt.sh` locale sync.
- Language form in `base.html` + `<html lang>`.
- Verify: `manage.py check`, switch language sets cookie, page reloads without
  errors, English unchanged.

**Phase 1 — shell + auth + audit**
`base.html`, login/register/profile, password reset (email + subject), API
keys, tags, admin transfer, audit log + `_log_description.html`.
Wraps the shortest, highest-traffic strings.

**Phase 2 — dashboard**
`rig_list.html`, `_rig_table.html`, `_rig_status_badge.html`, `_rig_tags.html`,
`_rig_name.html`, `rig_detail.html`, `_metrics_cards.html`, `add_rig.html`
(prose only). Python: messages, rate-limit text, `UTILIZATION_BAND_LABELS` /
`display_label`, `gpu_filters.py` units. Template pluralization fixes.

**Phase 3 — report + charts**
`_report_table.html` (split into GPU / CPU-memory-disk / system commits),
chart dataset labels and `reason` strings via `gettext` (translated at build;
55s cache as accepted), `djangojs` catalog + 4 JS files.

**Phase 4 — Vast.ai + polish**
`vast_ai/report.html`, `vast_ai/views.py` `report_error` strings (or error codes
+ template translations), `reporting.py` labels, admin messages, localized
date filters.

Each phase is independent and testable; no phase touches URLs, models or cache
keys.

## 10. Testing

- `manage.py check`.
- Manual matrix in all four languages: nav, flash messages (perform tag/key/rig
  actions), rig list + filters, rig detail tabs, chart loading/empty/legend
  text, report table labels and tooltips, audit descriptions, password reset
  email subject + body.
- **Cache check (accepted behaviour):** switch `en → pl` on an open report and
  confirm the page chrome changes immediately and labels switch within 55s.
  Confirm no `KeyError`/exception from band-label comparisons.
- Placeholder/plural check: `msgfmt --check` on every `.po`.
- Optional automated tests: `translation.override('pl')` on a view message;
  `gettext_lazy` values not used in JSON.

## 11. Effort estimate

| Phase | Scope | Estimate |
|---|---|---|
| 0 | Settings, 2 URLs, locale tree, language form, deploy sync | 0.5 day |
| 1 | Shell/auth/audit (~120 strings) | 1 day |
| 2 | Dashboard + filters + plurals (~250 strings) | 2–3 days |
| 3 | Report table + chart labels + JS (~300 strings) | 2–3 days |
| 4 | Vast.ai + polish (~150 strings) | 1–2 days |
| Translations | pl/de/ru review by native speakers (~880 strings) | external, 2–4 days |

## 12. Branch

`plan/i18n-localization` (this document). Implementation starts from a fresh
`feat/i18n-localization` branch off `main` after this plan is approved.
