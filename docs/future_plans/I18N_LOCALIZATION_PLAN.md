# Plan: Localization (i18n) — Polish, German, Russian, English

Status: planning only (no code changes yet).
Revision 8 — review pass against the live tree: cache-invalidation call site
added (5.3.1), JS label-as-state fix (7.2), extra traps (7.7, 7.8), corrected
test design (10), counts and line references corrected. See §13.
Revision 7 — adds Phase T (pre-Phase 0 translations), fallback behaviour for
new untranslated sections (section 3.8), and the deploy policy: `sync_to_opt.sh`
only syncs `locale/`; `makemessages`/`compilemessages` stay in the development
loop.
Target languages: `pl`, `de`, `ru`, with `en` as the source language and fallback.

## 1. Short answer: which library?

**Django's built-in i18n framework** (GNU gettext). Nothing else is required:

- `django.utils.translation` (`gettext`, `gettext_lazy`, `ngettext`)
- `{% load i18n %}` template tags (`{% translate %}`, `{% blocktranslate %}`,
  `{% blocktranslate count %}`)
- `LocaleMiddleware` + `django.views.i18n.set_language`
- `django.views.i18n.JavaScriptCatalog` for strings in `static/js/*.js`

Django 6.1.1 (installed in `/opt/gpu_monitor/venv`) already ships compiled
`pl`/`de`/`ru` catalogs for Django's own messages (auth, admin, forms).

Not used: `django-rosetta` (optional later, browser translation UI),
`django-modeltranslation`, `django-parler`, `django-statici18n`, Babel.

## 2. Minimal-change decisions

| # | Decision | Why |
|---|---|---|
| 1 | **Cookie-based language** (`django_language`), no `i18n_patterns` | No URL changes; hardcoded paths and JS keep working |
| 2 | **No `User.language` field, no migration, no new middleware** | Cookie is enough; a language picked once stays in the browser |
| 3 | **Language in cache keys where the cached value contains translated text** (currently `report_…` and `chart_…`); data-only caches unchanged | Prevents cross-user label mixing (section 5) without fanning out every cache; the report invalidation must delete every language variant; no cache-config or backend change |
| 4 | **No new dependencies** | Built-in i18n + built-in JS catalog |
| 5 | **One template per page, no per-language template copies** | Translations live in `.po` files (section 3) |
| 6 | **English is the source language**; `en` has no catalog | Missing/untranslated entries fall back to English automatically |
| 7 | **No DB changes** | Nothing is stored per language except the language code in a cookie |
| 8 | **No API path or message changes** | `/api/v1/…` paths and agent-facing responses stay exactly as they are (section 2.1) |

New files: `locale/` catalogs. New code: settings lines, 2 URLs, 2 cache-key
suffixes plus a cache-invalidation loop (5.3.1), a language `<form>`, and
translation wrappers.

### 2.1 API paths and responses: not localized

API routes are not human-navigated; nothing about them changes. No prefix, no
`Accept-Language` negotiation, no localized errors.

| Endpoint | Consumer | Language behaviour |
|---|---|---|
| `/api/v1/ingest/` | agent on each rig | English; path + all messages unchanged |
| `/api/v1/health/` | monitoring | English; unchanged |
| `/api/v1/rigs/<uuid>/metrics/` | API client (not used by the UI) | English; unchanged |
| `/api/v1/rigs/<uuid>/chart-data/` | dashboard JS (`chart-base.js`) | path unchanged; **dataset labels are UI text** (chart legend) and are translated server-side; error messages stay English |

Why chart-data error messages stay English: `chart-loaders.js` reads
`payload.message` only to build an `Error` that is logged; the visible status
text is the JS string `'Unable to load chart data.'` (localized via the JS
catalog). So the JSON error contract does not need translation.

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
| Active language | browser cookie `django_language` (value `pl`/`de`/`ru`/`en`) | — | `set_language` view |
| English "version" | none | msgid is used | — |
| Database | **nothing added** | — | — |

The first fill of every `.po` comes from the approved Phase T translation TSV
(section 9); native-speaker review can refine entries afterwards without
changing the workflow.

No duplicate templates, no per-language URLs, no database rows, no JSON
translation files. A template is written once in English with tags;
`makemessages` extracts the English strings into each `.po`; at request time
Django substitutes `msgstr` for the active language.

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
├── templates/…            # one copy, English source text
├── static/js/…            # gettext('…') calls
└── gpu_monitor/settings.py
```

`LOCALE_PATHS = [BASE_DIR / 'locale']`. No per-app `locale/` dirs needed; app
templates (`vast_ai/templates/…`) are scanned from the project root and their
strings land in the same project catalog.

### 3.3 What a catalog looks like

English source text **is the key** (no synthetic IDs to invent):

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
msgctxt "short time unit"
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

# Same English string with two meanings
msgctxt "status badge"
msgid "Stale"
msgstr "Nieaktualny"
```

- Empty `msgstr` or `#, fuzzy` = untranslated → English `msgid` shown. Missing
  translations never break a page.
- Placeholders (`%(name)s`, `%(counter)s`) come from `{% blocktranslate %}`;
  translators may reorder words around them.
- `Plural-Forms` header is generated per language by `makemessages`; Polish and
  Russian get `nplurals=3`, German `nplurals=2`.
- Single-letter units (`d`, `h`, `m`, `s`) always carry
  `msgctxt "short time unit"` (7.3); without it, `d` collides with any other
  one-letter string in the catalog. Use
  `pgettext_lazy('short time unit', 'd')`, not plain `gettext_lazy('d')`.

### 3.4 Runtime behaviour

1. `LocaleMiddleware` calls `get_language_from_request()`: cookie
   `django_language` → `Accept-Language` → `LANGUAGE_CODE`.
2. Language is activated for the request.
3. `{% translate %}` / `gettext()` look up `msgid` in the active language's
   compiled `django.mo`; miss → English `msgid`.
4. `.mo` is tens of KB, cached in process memory; lookups are dict reads.
5. HTMX partials and chart JSON requests carry the cookie → same language.
6. `en` needs no catalog; activating it returns msgids.

`.po` is the editable source of truth; `.mo` is what Django reads. `gettext`
CLI is needed only for extraction/compilation, never at request time.

### 3.5 Creating and updating catalogs

```bash
sudo apt install gettext        # one-time, extraction/compile machine

cd /home/qrv/workspace/GPU-Rig-Monitoring-Platform/gpu_monitor
/opt/gpu_monitor/venv/bin/django-admin makemessages -l pl -l de -l ru \
    --ignore='staticfiles/*' --ignore='*/tests.py' --ignore='.venv/*'
/opt/gpu_monitor/venv/bin/django-admin makemessages -d djangojs -l pl -l de -l ru \
    --ignore='staticfiles/*' --ignore='.venv/*'
/opt/gpu_monitor/venv/bin/django-admin compilemessages

for f in locale/*/LC_MESSAGES/*.po; do
    msgfmt --check -o /dev/null "$f"
done
```

`gettext` is not installed in this environment today (`msgfmt` not found), so
the `apt install` line is a real prerequisite. The `--ignore` flags keep
`*/tests.py` (present under `gpu_monitor/`) and any local `staticfiles/` out of
the catalog. `-d djangojs` scans `.js` only; inline `<script>` text is handled
in the template (7.7).

When English source text changes, re-running `makemessages` merges old
translations and marks changed entries `#, fuzzy`; they fall back to English
until updated.

### 3.6 Version control and deployment

- Commit `*.po`.
- `.gitignore` ignores `*.mo` and `*.pot` today. **Recommendation: commit `*.mo`**
  (remove `*.mo` from `.gitignore`) so production needs no gettext; `*.pot`
  stays ignored.
- `scripts/sync_to_opt.sh` must copy `gpu_monitor/locale/` →
  `/opt/gpu_monitor/locale/` (step next to templates/static), otherwise the
  deployed server stays English.
- Add `.gitattributes` entries `*.mo binary` and `*.po text eol=lf` so a Windows
  checkout cannot corrupt committed binary catalogs.

**`makemessages` is a developer step, not a deploy step — it will NOT be added
to `sync_to_opt.sh`.** Reasons:

- `makemessages` rewrites `.po` files from the current source: it adds new
  msgids, removes obsolete ones and marks changed entries `#, fuzzy`. Running it
  during deploy would mutate translations on the server without review, and a
  fuzzy entry falls back to English — i.e. a deploy could silently regress
  existing translations.
- The deploy direction is one-way (workspace → `/opt`); server-side `.po` edits
  would never come back to git, so they would be lost on the next sync.
- It requires `gettext` on every machine that runs the deploy and makes the
  deploy depend on source-string extraction rather than on reviewed files.

Extraction/translation stays in the development loop (section 3.5, Phase T and
Phases 1–4): run `makemessages` from `gpu_monitor/` in the workspace, fill
translations, run `compilemessages`, commit `.po` + `.mo`, then sync.

`compilemessages` is likewise **not** in `sync_to_opt.sh` under the recommended
policy, because `.mo` is committed. If the project later decides not to commit
`.mo`, add one step after the locale sync in `sync_to_opt.sh`:

```bash
cd "$OPT/gpu_monitor" && source venv/bin/activate \
    && python3 manage.py compilemessages
```

and require `gettext` on the deploy host. With committed `.mo` the deploy only
needs the file sync; the script already restarts gunicorn at the end, which
makes the new workers load the new `.mo` catalogs.

Optional developer helper (not called by deploy): a `scripts/update_translations.sh`
that activates the venv, runs `makemessages -l pl -l de -l ru` and
`makemessages -d djangojs -l pl -l de -l ru`, then `compilemessages` and
`msgfmt --check` on every `.po`. It is a convenience wrapper around the commands
in 3.5, run before committing.

### 3.7 Where the user's choice is stored

- Cookie `django_language` (value only, e.g. `pl`), set by `set_language`.
- Django's default `LANGUAGE_COOKIE_AGE` is `None` → session cookie, lost on
  browser close. Set `LANGUAGE_COOKIE_AGE = 365 * 24 * 60 * 60` so "pick once"
  survives restarts.
- Optional later: `User.language` (10-char code) + 6-line middleware. Additive;
  only adds cross-device sync, costs a migration.

### 3.8 Fallback behaviour when a new section has no translations

Adding a new section without translations **does not break the page**. Django
falls back to the English source string for every missing translation; the page
returns 200/302 as usual and only that section appears in English.

Verified with Django 6.1.1 in this environment (template render under
`translation.override('pl')` with no `pl` catalog):

| Situation | Result |
|---|---|
| New text added as plain HTML, no translation tags | Rendered as written (English) |
| `{% translate "New Section" %}` / `gettext("…")`, no `.po` entry | English `msgid` returned (`DjangoTranslation._new_gnu_trans(..., use_null_fallback=True)`) |
| `.po` entry exists but `msgstr ""` or `#, fuzzy` | Entry ignored → English `msgid` |
| Whole language catalog missing (`pl` has no `django.mo`) | `NullTranslations` fallback → every string English |
| `{% blocktranslate count %}` untranslated under `pl`/`ru` | English text and **English 2-form plural rule** (`1 new rig` / `3 new rigs`), no error |
| JavaScript `gettext('…')` with no `djangojs` entry | Original English string returned |

Consequences for a half-translated UI: old sections stay in the user's language,
the new section shows English. That is a mixed-language page, not a failure —
visible in review, no exception, no empty labels. The same applies if a
translation is added later but `compilemessages` or the deploy locale sync is
missed: server keeps serving the previous `.mo`, or English if there was none.

**What can actually break a page** (none of it is "missing translation"; all are
code/template mistakes):

- Using `{% translate %}` / `{% blocktranslate %}` in a template without
  `{% load i18n %}` → `TemplateSyntaxError` (500). Every new template needs its
  own `{% load i18n %}`; `{% extends %}` does not provide it.
- Malformed `{% blocktranslate %}` (unclosed, nested) → `TemplateSyntaxError`.
- Passing a `gettext_lazy` object into `json.dumps` / a JSON `Response` →
  `TypeError: Object of type __proxy__ is not JSON serializable`. Use eager
  `gettext` for values placed in chart JSON/responses (section 5/7.2).
- Broken `.po` syntax fails `compilemessages`/`msgfmt` (a build/deploy failure);
  at runtime the old `.mo` keeps being used, so the page still works.
- Missing variable in `{% blocktranslate %}` renders empty in that spot, not a
  500 (verified: `Hello {{ name }}` with no `name` → `Hello `).

**Detection instead of user-visible surprise:** because missing translations fail
*soft* (English), nothing raises. Run a release check after adding sections:
`makemessages`, then assert no `msgstr ""` / `#, fuzzy` in the affected rows (the
Phase T TSV QA does the same for the initial set), then `compilemessages`. A
simple unit test can render the new template under `pl` and fail if the msgid is
returned, if strict completeness is wanted for a page.

## 4. Compatibility with the URL strategy

The minimal approach **is** the cookie-based strategy. Compatible by
construction. What stays untouched:

- `gpu_monitor/urls.py` gains only `path('i18n/', include('django.conf.urls.i18n'))`
  and `path('jsi18n/', JavaScriptCatalog.as_view(), name='javascript-catalog')`.
- Hardcoded paths remain valid: `LOGIN_URL`, `LOGIN_REDIRECT_URL`,
  `LOGOUT_REDIRECT_URL` (settings), `success_url='/accounts/password-reset/done/'`
  and `'/accounts/reset/done/'` (`accounts/urls.py`),
  `response['HX-Redirect'] = '/dashboard/rigs/'` (`dashboard/views.py`),
  `'/api/v1/rigs/' + uuid + '/chart-data/?'` (`static/js/chart-base.js`).
  Under `i18n_patterns` every one of these would need `reverse()`/prefix logic.
- HTMX partials and chart JSON carry the cookie → localized without prefixed URLs.
- `/api/v1/…` routes unchanged, English (section 2.1).
- Flow: selector → `POST /i18n/` (`set_language`, `next` field) sets cookie and
  redirects → all later requests localized.
- First visit without cookie: `LocaleMiddleware` falls back to
  `Accept-Language`, then `LANGUAGE_CODE`. A Polish browser sees Polish before
  choosing — normally desired; forcing English would need custom middleware.
- Adding `User.language` later is additive: field + migration + middleware; URLs,
  views, templates, caches unchanged.

```python
LANGUAGE_CODE = 'en'
LANGUAGES = [('en', 'English'), ('pl', 'Polski'), ('de', 'Deutsch'), ('ru', 'Русский')]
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

Native language names are literals, not translated. `LocaleMiddleware` must sit
after `SessionMiddleware` and before `CommonMiddleware`.

## 5. Caches, language mixing, and how to prevent it

### 5.1 Cache inventory

| Cache | TTL | Scope | Contains UI text? |
|---|---|---|---|
| `rig_light_{uuid}` | 30s | `dashboard/views.py:54` | no (status, last_seen, JSON) |
| `lsnap_{uuid}` | 50s | `dashboard/views.py:595` | no (ORM snapshot) |
| `report_{uuid}_{range_hours}` | 55s | `dashboard/views.py:906` (set 910; deleted at `metrics_app/serializers.py:779`) | **yes** — `gpu_robust_stats[*].label`, conditional-temperature `reason` text, band labels |
| `chart_{uuid}_{version}_{metric}_{range}_{bucket}_{window}_g…` | 55s | `metrics_app/views.py:490` | **yes** — dataset labels (`Memory Used`, `Uptime (days)`, `Errors/min`, `Active Job`, `Read MB`, …) |
| `chart_v_{uuid}` | 1h | `metrics_app/serializers.py:789` | no (version marker) |
| rate-limit timestamps | 60s | `dashboard/views.py:147` | no |

Only two caches carry text. Production runs gunicorn with `--workers 4`
(`deploy/gunicorn.service`), and `LocMemCache` is per process — each worker has
its own copy of these entries.

### 5.2 What "briefly mix labels" actually means

`Cache` is shared by all users in a worker; the key has no user and (today) no
language. `report_{uuid}_24` is one entry for the whole server.

Example (four workers, so both requests must land on the same worker for this
to happen):

1. `t=0` — user A, language `pl`, opens the Report tab for rig X. Cache miss:
   `_build_report_context` runs and stores a dict whose `gpu_robust_stats`
   labels and `reason` sentences are Polish. TTL 55s.
2. `t=10` — user B, language `en`, opens the same rig/range on the same worker.
   Cache hit → the table body contains Polish metric names ("Temperatura",
   "Użytkowanie rdzenia", …). The page around it — nav, tab title, table
   headers, tooltips — is English, because those are rendered from templates for
   B's request. Result: one table with mixed-language rows.
3. `t=56` — entry expires. The next request on that worker rebuilds it in that
   requester's language (and can then be served to the other language).

**Important correction to "bounded to 55s":** 55s bounds the *cache entry*, not
what the user sees. The report table and charts are fetched once when the tab
is opened or the range is changed; they are **not** on the 15–30s HTMX polling
loop (`htmx_metrics` / `htmx_rig_status` hold no cached text). So B's already
rendered table stays mixed until B reloads, switches range, or reopens the tab —
which can be minutes. The same applies when a user switches language while a
report/chart tab is open.

Same mechanism for `chart_…`: `ChartDataView` caches the JSON including dataset
labels for 55s per worker; the chart legend can arrive in the other user's
language.

Scale of the text affected: report — 8 robust-stat labels (rendered in the
24h view), 2 `reason` sentences, band labels; charts — ~10 dataset label
literals. Data values (numbers, timestamps, series) are language-neutral and
unaffected, and after the fix in 7.2 no logic reads a translated label.

### 5.3 Cache language policy and the fix

**Policy:** the active language is part of the cache key whenever the cached
value contains user-visible translated text. Caches that hold only data
(numbers, datetimes, ids, JSON telemetry arrays, ORM objects) keep their keys
unchanged. This is what "use language in cache where necessary" means here: it
is required for correctness, and scoping it to text-bearing caches keeps the
bloat at at most four variants of two keys instead of four variants of every
cache.

Applied to the current codebase, that is exactly these two keys:

| Cache | Cached value contains | Key change |
|---|---|---|
| `report_{uuid}_{range_hours}` | robust-stat labels, conditional `reason` sentences, band labels | append `_{get_language()}` |
| `chart_{uuid}_…` | dataset labels in chart JSON | append `_{get_language()}` |
| `rig_light_…`, `lsnap_…`, `chart_v_…`, rate limits | no translated text | none |

Rule for any future cache added to the project: if the cached value is built
with `gettext()`/`{% translate %}` output, or contains display labels/prose,
include the language in the key; if it contains only data, do not.

### 5.3.1 Exact code change (2 keys + 1 invalidation loop)

No new cache backend, no cache alias, no setting, no middleware, no `Vary`
header, no per-language cache configuration.

`dashboard/views.py`:

```python
from django.utils.translation import get_language
...
cache_key = f'report_{uuid}_{range_hours}_{get_language()}'
```

`metrics_app/views.py` (in `ChartDataView.get`, around line 490):

```python
from django.utils.translation import get_language
...
cache_key = (
    f'chart_{uuid}_{chart_version}_{metric}_{range_hours}_{bucket_minutes}'
    f'_{window_key}'
    f'_g{gpu_index}_{int(multi_gpu)}{int(multi_disk)}'
    f'{int(multi_iface)}{int(multi_mem)}'
    f'_{get_language()}'
)
```

`metrics_app/serializers.py:779` **invalidates** the report cache after ingest:

```python
for hours in (24, 168, 720):
    cache.delete(f'report_{rig_uuid}_{hours}')
```

With the suffix alone this deletes nothing and the report stays stale for the
TTL after new telemetry. It must delete every language variant — and the module
currently imports neither `settings` nor `get_language`:

```python
from django.conf import settings
...
for hours in (24, 168, 720):
    cache.delete_many(
        [f'report_{rig_uuid}_{hours}_{lang}' for lang, _ in settings.LANGUAGES]
    )
```

This is the only report-cache delete in the codebase (verified); chart entries
are invalidated by bumping the `chart_v_…` version segment, so no chart delete
needs changing.

`cache.set(...)` calls, TTLs and values are unchanged. Imports go at module top
(project convention forbids inline imports): `get_language` in both view modules
and `settings` in `metrics_app/serializers.py`. `get_language()` always
returns the active code (`en` when nothing is activated), so the suffix is
always present and stable; cookie values (`pl`, `de`, `ru`) are validated by
`set_language` against `LANGUAGES`.

Effect:

- Polish and English requests use different entries → no cross-user mixing, no
  mixing after a language switch, no reliance on cache expiry.
- Entries for languages not in use are never created; old unsuffixed entries
  expire naturally within 55s — no flush, no migration.

Cost (measured, not estimated): I built a real report context for rig
`a750c28d-104c-425e-bf3d-9aec9e37840e` (67 keys) and pickled it — **3.0 KB**.
Four languages = ~12 KB per rig/range; chart payloads are similar or smaller.
`CACHES` allows 10,000 entries with `CULL_FREQUENCY: 3`; adding one short
suffix per key is negligible. The only effect is at most ×N entries, where N is
the number of languages actually used (≤4), and only for entries active within
the last 55s.

### 5.4 Alternatives considered (and why not)

| Alternative | Change size | Verdict |
|---|---|---|
| Language suffix in the 2 keys + invalidation loop (adopted) | 2 keys + 1 loop | **Chosen** — smallest correct change, removes the problem completely, stays within the cache-language policy |
| Remove labels from cached data: cache stable label keys, translate at render (`{% translate %}`) or in JS via `djangojs` | Chart JSON contract change + JS label mapping + template changes for report labels/`reason` | Larger, touches JS and report context; not justified when this small change fixes it |
| Disable caching for report/chart | 2 lines but loses caching | Rejected: report runs ~10 aggregate queries, charts scan time-series; that is why these caches exist |
| Separate cache alias per language (`CACHES['pl']`…) | settings + call-site routing | Over-engineered; the suffix already achieves isolation |
| Shorter TTL | tuning only | Reduces but does not remove mixing; increases DB load |

### 5.5 Why the suffix is required (rather than ignoring the cache)

Ignoring the language would technically function: pages would render, numbers
would be correct, and only a handful of labels are affected. It would still be
unacceptable for this deployment. With four gunicorn workers, multiple accounts
and four languages, staff view the same rigs, so mixed-language labels can
persist in an open report/chart tab until the user reloads, and the same thing
happens right after a user switches language. "It renders" is not the same as
"correct for the user who asked".

The language key is therefore part of the plan (Phase 0), not an optional
follow-up. The cost is two key suffixes plus one invalidation loop, at most four entry
variants for two caches, and no configuration change: the rest of the design —
views, templates, readers of these caches — does not change shape.

## 6. What must change (overview)

0. **Translations first (Phase T, section 9)**: full English string inventory +
   glossary + `pl`/`de`/`ru` translations in a TSV, approved before Phase 0.
1. **Settings**: section 4 block.
2. **URLs**: 2 entries (i18n include, JavaScriptCatalog).
3. **Cache keys**: `get_language()` suffix on `report_…` and `chart_…`, plus the
   report-cache invalidation loop (5.3.1).
4. **Templates** (29 files, ~695 text nodes + ~185 attributes): `{% load i18n %}`,
   `{% translate %}` / `{% blocktranslate %}`, `<html lang>`, language form,
   chart titles via `{% translate … as var %}`.
5. **Python**: ~43 `messages.*` strings (37 `accounts/views.py`, 5
   `accounts/admin.py`, 1 `vast_ai/views.py`), rate-limit text,
   chart dataset labels, Vast.ai `report_error` strings, admin messages.
6. **Filters**: `gpu_filters.py` unit strings and `'Never'` (7.3).
7. **JS**: 5 files (~50 strings) + inline JS in `vast_ai/report.html`,
   `gettext('…')` / `ngettext(…)` + catalog `<script>` tag.
8. **Locale files**: `locale/{pl,de,ru}/LC_MESSAGES/*.po|*.mo`.
9. **Deploy**: locale sync (rsync only, no `makemessages`) in
   `scripts/sync_to_opt.sh`; commit `.mo`; `.gitignore` change.

Not translated: brand names, shell commands/paths in `add_rig.html`, API routes
and API messages, stored data (`Rig.name` default).

Accepted limitations (stated so they are not read as bugs later): agent-reported
error strings stay as sent (English); Vast.ai upstream names/statuses stay
English; timestamps stay in UTC (`TIME_ZONE='UTC'`) — formats localize, instants
do not shift; Django admin chrome localizes through Django's own catalogs, but
project admin model/field labels stay English unless model `verbose_name`s are
converted (needs `AlterField` migrations — out of scope), while custom admin
`short_description`s and messages are wrapped in Phase 4.

## 7. The eight traps — minimal fixes

### 7.1 Cache language mixing — handled by the policy in 5.3

`get_language()` is appended to the two text-bearing cache keys
(`report_…`, `chart_…`) per the cache-language policy; data-only caches
(`rig_light_…`, `lsnap_…`, `chart_v_…`, rate limits) stay unchanged. The one
other cache change is the report invalidation loop (5.3.1), which must delete
every language variant.

### 7.2 Translated labels used as logic keys

**What breaks:** `UTILIZATION_BANDS` labels (`'Low'`, `'Medium'`, `'High'`) are
compared in `dashboard/views.py` (1367–1369) and in `_report_table.html` (line
310); `'>100%'` is a label too. Translating `label` breaks those comparisons.
`gpu_robust_metric_labels` (1189–1198) is display-only.

**Least-change fix:** keep `label` as a stable English key; add `display_label`.

```python
# dashboard/views.py — module level
# gettext_lazy: eager gettext here would freeze English at import time.
UTILIZATION_BAND_LABELS = {
    'Low': gettext_lazy('Low'),
    'Medium': gettext_lazy('Medium'),
    'High': gettext_lazy('High'),
}

# in summarize_conditional_band(), when building the band dict:
'display_label': UTILIZATION_BAND_LABELS.get(label, label),
```

Template: `{{ band.display_label }}`; all `{% if band.label == "Low" %}` /
`">100%"` comparisons unchanged; numeric `%`-range bands fall back to their own
label. For `gpu_robust_metric_labels`, wrap each label in `_()` (display-only;
translated text in the language-suffixed cache is correct).

`UTILIZATION_BAND_LABELS` values are lazy proxies placed into a pickled cache
dict: verified picklable in Django 6.1.1, and they resolve at render time, so
they neither freeze English at import nor leak across requests.

**What also breaks (found in review): JS uses display text as state.**
`static/js/app-base.js` `toggleAllOwnerEmails()` tests
`span.textContent === 'Show emails'` and writes `'Show emails'` / `'Hide emails'`
back into that span (`rig_list.html:24`). Once the label is translated the
comparison never matches: the button cannot toggle emails off and rewrites the
label in English. It is the only text-comparison of this kind in the JS
(verified), but it must be fixed in the same phase.

```js
// keep state in a data attribute on the span (add the hook in rig_list.html)
const span = document.querySelector('[data-emails-toggle]');
const shown = span.dataset.shown === 'true';
span.dataset.shown = String(!shown);
span.textContent = gettext(!shown ? 'Hide emails' : 'Show emails');
```

`chart-loaders.js` keys datasets by `dataset.label`, but those labels are
interface names straight from telemetry (`eth0`), not translated UI text, so that
lookup stays safe; the `' Read'` / `' Write'` / `' RX'` / `' TX'` / `' Errors'`
suffixes are label text — see 7.7.

### 7.3 `last_seen_short` does English word surgery

**What breaks:** `gpu_filters.py:last_seen_short()` calls `timesince()` (already
localized) then `.replace('days','d')`, `.replace('hours','h')`, … and a
`[dhm]` regex. In `pl`/`de`/`ru` the replacements never match; cells show long
localized strings instead of `2d, 3h`. Also returns `'Never'`.

**Least-change fix:** format from `diff_s` with translated unit abbreviations,
same output shape:

```python
# module level in gpu_filters.py; pgettext_lazy resolves per request and the
# msgctxt keeps one-letter msgids from colliding elsewhere in the catalog
_DAYS = pgettext_lazy('short time unit', 'd')
_HOURS = pgettext_lazy('short time unit', 'h')
_MINUTES = pgettext_lazy('short time unit', 'm')
_SECONDS = pgettext_lazy('short time unit', 's')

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

`time_since()` (uptime, `gpu_filters.py:202`) has the same hardcoded `d`/`h`/`m`
and two `'0s'` returns (lines 219, 232); use the same constants there. The rewrite
also drops the inline `from django.utils.timesince import timesince` /
`import re` inside `last_seen_short` (project forbids inline imports).
`'—'` and symbols in `gpu_compact_summary_json` stay.

### 7.4 Plurals (Polish/Russian have 3 forms)

**What breaks:** `{{ n }} rig{{ n|pluralize }}` supports 2 forms; pl/ru need 3.

**Least-change fix:** template-only `{% blocktranslate count %}`:

```django
{% blocktranslate count counter=total_count trimmed %}
One rig
{% plural %}
{{ counter }} rigs
{% endblocktranslate %}
```

Only five templates use `pluralize` today (`accounts/_key_row.html`,
`accounts/api_keys.html`, `accounts/admin_transfer_keys.html`,
`accounts/tags.html`, `_report_table.html`); the other files below hard-code
plural nouns and gain pluralization here. Sites: `rig_list.html`,
`rig_detail.html` (`state changes`, `errors`),
`accounts/_key_row.html`, `accounts/api_keys.html`,
`accounts/admin_transfer_keys.html`, `accounts/tags.html`,
`audit/_log_description.html`, `_metrics_cards.html`, `_report_table.html`,
`vast_ai/report.html`. Untranslated output is the English singular/plural.

### 7.5 Sentences split around HTML / across lines

**What breaks:** `audit/_log_description.html` concatenates fragments separated
by `<strong>` tags; German/Russian/Polish word order differs.

**Least-change fix:** one `{% blocktranslate %}` per branch with named
placeholders; drop inner `<strong>` splitting (wrap the whole line if emphasis
is needed):

```django
{% blocktranslate with name=target_name from_email=log.metadata_json.from_user_email to_email=log.metadata_json.to_user_email trimmed %}
Transferred API key "{{ name }}" from {{ from_email }} to {{ to_email }}
{% endblocktranslate %}
```

Same for `tag.added`/`tag.removed`, `rig.renamed`, `apikey.transferred`. Action
codes stay stored identifiers.

### 7.6 `add_rig.html` mixes prose with commands

**What breaks:** 87 strings interleaved with shell commands, paths, URLs, JSON
samples. Translating blocks wholesale alters commands.

**Least-change fix:** wrap only `<p>`, `<h3>`, `<li>` and hints in
`{% blocktranslate %}`; leave every `<pre><code>…</code></pre>`, path, URL,
config key and sample output byte-identical. Buttons/labels use
`{% translate %}`.

### 7.7 Other small items

- **Dates:** `_report_table.html` `|date:"M d, Y H:i:s"` → `|date:"Y-m-d H:i:s"`.
  This keeps seconds and matches the `Y-m-d H:i` timestamps used elsewhere.
  `SHORT_DATETIME_FORMAT` and `DATETIME_FORMAT` for `pl`/`de`/`ru` carry **no
  seconds** in Django 6.1.1 (verified), and `SHORT_*` would change the English
  rendering too (`m/d/Y P`); don't use them here.
- **Chart titles:** `{% translate "GPU Temperature" as t %}` then
  `{% include … with title=t %}` (29 cards).
- **JS catalog:** `<script src="{% url 'javascript-catalog' %}">` in `base.html`
  **before** `app-base.js` (a bottom-of-page script, verified). Use
  `gettext('…')` / `ngettext(…)` in `app-base.js`, `chart-base.js`,
  `chart-loaders.js`, `chart-registry.js`, `chart-runtime.js` — **5 files,
  ~50 strings** (`chart-colors.js` has no UI strings; `rig-detail.js` only
  dev console messages). `JavaScriptCatalog` reads `djangojs.mo` from
  `LOCALE_PATHS` (verified).
- **Inline JS is not extracted by `djangojs`:** `makemessages -d djangojs` scans
  `.js` only. The visible inline string in `vast_ai/report.html`
  ("No earnings data available for this period.") must be rendered server-side:
  `{% translate "No earnings data available for this period." as t %}` then
  `var msg = "{{ t|escapejs }}";` — never raw `{{ t }}` inside a JS literal.
- **Concatenated labels/suffixes:** `chart-loaders.js` builds legend names as
  `dataset.label + ' Read'`, `+ ' Write'`, `name + ' RX' / ' TX'`, and
  `'<name> Errors'`; `chart-base.js` falls back to `'Unnamed series'`;
  `chart-registry.js` appends unit text (`' MHz'`, `' IOPS'`, `' days'`).
  Translate the suffix with `gettext(...)` (or restructure into one whole legend
  label); never concatenate translated fragments.
- **Plural JS fragments:** `'Loading ' + n + ' charts…'` and
  `n + ' charts loaded · …'` (`chart-runtime.js`) must become
  `ngettext('Loading %s chart…', 'Loading %s charts…', n)`; PL/RU plural rules
  cannot be expressed by translating fragments independently.
- **" ago" suffixes:** three templates append a hard-coded ` ago`:
  `_rig_table.html:50`, `_rig_status_badge.html:12`,
  `_report_table.html:434`. Wrap the sentence, not the word:
  `{% with elapsed=…|timesince %}{% blocktranslate with time=elapsed %}Detected at {{ time }} ago{% endblocktranslate %}{% endwith %}`
  (same shape for `{{ …|last_seen_short }} ago`).
- **Filter fallback literals:** `|default:"Unknown"`, `|default:"<not set>"`,
  `|default:"Never"` (`_rig_table.html`, `audit/…`,
  `vast_ai/report.html:691`) hide English in filter arguments, where a tag
  cannot be placed. Precompute with
  `{% translate "Unknown" as t_unknown %}` and use `|default:t_unknown`.
- **Quoting/escaping:** for msgids containing `'` or `"` (or used inside
  `title="…"`), use `{% translate "…" as t %}` first. `{% blocktranslate %}`
  output is not autoescaped (variables are): literal `&lt;30%` in a msgid is
  fine, but never let a translation inject HTML.
- **Stored names:** `Rig.name` default `'Unnamed Rig'` and ingest fallback stay
  English (stored data, not UI).
- **Status labels:** hardcoded in `_rig_status_badge.html` / `_rig_table.html`;
  translate there.
- **Numbers:** see 7.8.

### 7.8 Number formatting bypasses the locale

**What breaks:** template `{{ v|floatformat:1 }}` follows the active locale
(`1,5` in `pl`/`de`/`ru`), but the filters use Python f-strings:
`format_bytes_total` (`f'{v:.1f} TB'`), `format_iops` (`f'{v:.1f}M/k'`),
`format_throughput_mb` (`f'{v:.1f}'`). After Phases 1–3 the same page shows both
`1,5 GB/s` and `1.5 TB`. Verified: no JS reads these strings (no `parseFloat` /
`parseInt` / `Number(` on DOM text), so changing the separator is safe.

**Least-change fix:** in `gpu_filters.py`, import
`from django.utils.formats import number_format` at module top and format
decimals through it (`number_format(v / 1e9, 1) + ' GB'`); integer outputs can
stay or use `number_format(v, 0)`. Chart JSON carries raw numbers and is
unaffected.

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

<form action="{% url 'set_language' %}" method="post">
  {% csrf_token %}
  <input type="hidden" name="next" value="{{ request.get_full_path }}">
  <label class="sr-only" for="language-select">{% translate "Language" %}</label>
  <select id="language-select" name="language" onchange="this.form.submit()">
    {% get_available_languages as LANGS %}
    {% for code, name in LANGS %}
      <option value="{{ code }}"{% if code == LANGUAGE_CODE %} selected{% endif %}>{{ name }}</option>
    {% endfor %}
  </select>
  <button type="submit" class="sr-only">{% translate "Switch language" %}</button>
</form>
```

Placement: right side of the `base.html` navbar, next to logout, so it also
appears on the login page (login extends `base.html`, verified). `base.html`
has no `hx-boost` (verified), so this posts normally. `next` is
`request.get_full_path`, so query strings (`?days=30`, report tabs) survive the
switch. `onchange` is the JS fast path; the `sr-only` submit button keeps
keyboard and no-JS users working. `{% get_available_languages %}` passes the
native `LANGUAGES` names through `gettext()`; since they are not in any catalog
they stay native — do not add them to the TSV.

## 9. Phased implementation

### Phase T (pre-Phase 0) — Translate all UI texts into Polish, German, Russian

**This phase runs before Phase 0 and is a gate: Phase 0 does not start until the
translation deliverable is approved.** English stays the source language; the
three targets are `pl`, `de`, `ru`. Translation is produced by the implementer
(not deferred to external translators); native-speaker review is optional and
can happen after the approval gate, before the translated UI ships.

**Deliverables**

1. `docs/future_plans/i18n/ui_strings.tsv` — one row per translation unit:

   | id | source_en | context | pl | de | ru | forms | status |
   |---|---|---|---|---|---|---|---|
   | 0001 | Fleet Overview | templates/dashboard/rig_list.html:9 | Przegląd flot | Flottenübersicht | Обзор парка | singular | draft → approved |

   `id` is a stable row key (not used by Django); `source_en` is the exact
   English msgid; `context` is file:line or section; `forms` marks plural
   entries; `status` is `draft`/`approved`. Expected volume: ~695 template text
   nodes + ~185 attributes + ~43 Python messages + ~50 JS strings, deduplicated
   to ~550 unique units.

2. `docs/future_plans/i18n/glossary.md` — fixed terminology per language so the
   same English term always gets the same translation (rig, fleet, telemetry,
   tag, API key, snapshot, stale/offline, power draw, fan speed, cooling
   efficiency, VRAM, uptime, dashboard, report, Activity, …). Glossary rows are
   reviewed first; they are the seed of every translation.

3. `docs/future_plans/i18n/TRANSLATION_NOTES.md` — decisions on ambiguous terms
   (e.g. whether "rig" is a loanword in Polish, formal vs informal address,
   capitalization of German nouns, Russian plural patterns) and on what is never
   translated.

**Translation rules encoded in this phase**

- **English is the source**; no `en` translation rows are needed beyond
  `source_en`.
- **Never translate:** brand/product names (`GPU Rig Monitor`, `Vast.ai`,
  `GitHub`, `NVIDIA`, `Docker`), units and symbols (`°C`, `%`, `W`, `MHz`,
  `GB/s`, `kWh`), shell commands, file paths, config keys, URLs, JSON samples,
  API routes/messages.
- **Placeholders preserved exactly:** `%(name)s`, `%(counter)s`, `{{ var }}`
  and any `${…}` in JS; translators may reorder words around them.
- **Plural forms:** Polish 3 (`one` / `few` / `many`), Russian 3, German 2;
  English 2. For every plural row the TSV carries the corresponding number of
  forms; `blocktranslate count` strings are translated as a whole singular +
  plural pair, not word-by-word.
- **Sentences, not fragments:** strings that are currently split around HTML
  (`audit/_log_description.html`) are first rewritten into the final
  whole-sentence English form in this phase, so the translation is of the final
  msgid (section 7.5). The rewritten English stays in the templates when
  implemented.
- **Length awareness:** nav items, tab labels, buttons and table headers are
  kept short enough for the existing Tailwind layout; where German/Russian
  naturally run longer, the TSV records the shorter alternative chosen.
- **Context notes** go in the TSV `context` column and become `# Translators:`
  comments in the `.po` files.

**Workflow**

1. Extract the inventory from the current `main` code (templates, Python
   messages, JS literals) into the TSV; deduplicate by `source_en`.
2. Write the glossary and agree terminology first.
3. Translate every row into `pl`, `de`, `ru` (English left as source).
4. Automated QA on the TSV:
   - placeholder parity between `source_en` and every target cell;
   - plural-form count per language;
   - glossary term consistency (same term → same translation);
   - no target cell left as the English string unless on the do-not-translate list;
   - no HTML tags introduced/removed; no changed punctuation in units/commands.
5. Show the user a sample for approval: nav/menu, Fleet Overview, rig detail
   tabs, 20 report-table labels + 2 tooltips, 5 messages, 5 audit sentences.
6. Commit the TSV, glossary and notes on the feature branch. **Only then start
   Phase 0.**

**How later phases consume it**

- Phase 0 creates the empty `locale/{pl,de,ru}/LC_MESSAGES/` tree; it does not
  translate anything.
- Phase 1–4 wrap the strings, run `makemessages`, and fill each `.po` `msgstr`
  from the TSV by exact `source_en` match (script-backed; unmatched msgids are
  flagged and translated on the spot, then added back to the TSV).
- `compilemessages` after filling; the TSV remains the translation memory for
  future edits.

**Phase 0 — infrastructure (no visible text change)** — starts only after
Phase T is approved.
- Settings block, 2 URL entries, `LANGUAGE_COOKIE_AGE`.
- `locale/` with empty `pl`/`de`/`ru` catalogs (`.po` + `.mo`).
- `get_language()` suffix on the 2 cache keys **and** the
  `metrics_app/serializers.py` invalidation loop (5.3.1).
- `.gitignore` decision and `sync_to_opt.sh` locale sync (rsync of
  `gpu_monitor/locale/` only; **no** `makemessages` / `compilemessages` in the
  deploy script while `.mo` is committed).
- `<html lang>` + language form in `base.html`.
- Verify: `manage.py check`; switch sets cookie; cache language isolation test
  (section 10); English unchanged.

**Phase 1 — shell + auth + audit**
`base.html`, login/register/profile, password reset (email + subject), API keys,
tags, admin transfer, audit log + `_log_description.html`.

**Phase 2 — dashboard**
`rig_list.html`, `_rig_table.html`, `_rig_status_badge.html`, `_rig_tags.html`,
`_rig_name.html`, `rig_detail.html`, `_metrics_cards.html`, `add_rig.html`
(prose only). Python: messages, rate-limit text, `UTILIZATION_BAND_LABELS` /
`display_label`, `gpu_filters.py` units/`pgettext`/`number_format`, pluralization,
`app-base.js` email-toggle state fix (7.2), " ago"/`|default:` template fixes.

**Phase 3 — report + charts**
`_report_table.html` (GPU / CPU-memory-disk / system commits), chart dataset
labels + `reason` strings via `gettext`, `djangojs` catalog + 5 JS files (~50
strings; plural `ngettext`, label suffixes), `|date:"Y-m-d H:i:s"` + " ago" fix.

**Phase 4 — Vast.ai + polish**
`vast_ai/report.html`, `vast_ai/views.py` `report_error`, `reporting.py` labels,
admin messages + `short_description`s, inline `report.html` JS via
`{% translate … as %}` + `escapejs`, `'Never'`/`|default:` fallbacks.

## 10. Testing

- **Phase T gate:** TSV QA passes (placeholder parity, per-language plural
  counts, glossary consistency, no unintended English left), the rewrites of
  fragmented sentences are final, and the user has approved the sample. No
  Phase 0 work before this.
- `manage.py check`.
- Manual matrix in all four languages: nav, flash messages, rig list + filters,
  rig detail tabs, chart loading/empty/legend text, report table labels and
  tooltips, audit descriptions, password reset email subject + body.
- **Cache isolation (automated), two layers:**
  1. *Key isolation (works from Phase 0, with empty catalogs):* set
     `client.cookies[settings.LANGUAGE_COOKIE_NAME] = 'pl'`, request
     `/dashboard/rigs/<uuid>/report/?…` and
     `/api/v1/rigs/<uuid>/chart-data/…`; spy on `django.core.cache.cache.set`
     (or read the keys in `cache._cache`) and assert `report_…_pl` and
     `chart_…_pl` were written. Repeat with cookie `'en'`; assert four distinct
     keys. This fails today (two keys, no suffix).
  2. *Label isolation (after Phase 1–3 catalogs are compiled):* request with the
     `pl` cookie, then with `en` within the TTL; assert the second response
     carries the English label, not the Polish one.
  Do **not** use `translation.override('pl')` for the request test: with empty
  catalogs the labels stay English, so the assertion passes trivially, and
  `LocaleMiddleware` re-activates from the cookie/`Accept-Language` during the
  request. Set the cookie (or `HTTP_ACCEPT_LANGUAGE`).
- `msgfmt --check` on every `.po` (placeholder + plural form errors).
- Optional (after catalogs exist): `translation.override('pl')` unit test on a
  `messages.*` view.

## 11. Effort estimate

| Phase | Scope | Estimate |
|---|---|---|
| T (pre-0) | String inventory + glossary + `pl`/`de`/`ru` translation of ~550 units, QA, approval sample | 1–2 days |
| 0 | Settings, 2 URLs, locale tree, language form, 2 cache suffixes + invalidation loop, deploy sync | 0.5 day |
| 1 | Shell/auth/audit (~120 strings) | 1 day |
| 2 | Dashboard + filters + plurals (~250 strings) | 2–3 days |
| 3 | Report table + chart labels + JS (~300 strings) | 2–3 days |
| 4 | Vast.ai + polish (~150 strings) | 1–2 days |
| Native review (optional, after Phase T) | spot-check/fix approved `pl`/`de`/`ru` translations | external, 1–3 days |

Estimates assume LLM-assisted drafting against the TSV and glossary; they exclude
native-speaker review (separate row). Phase T's 1–2 days is the optimistic end
for ~550 units (~1,650 target cells).

## 12. Branch

`plan/i18n-localization` (this document). Implementation starts from a fresh
`feat/i18n-localization` branch off `main` after this plan is approved.

## 13. Review pass — Revision 8 (2026-12-28)

Reviewed against the live tree and Django 6.1.1. What was wrong or missing,
and where it is fixed:

| # | Finding | Fix in this revision |
|---|---|---|
| 1 | **Report cache invalidation would silently break.** `metrics_app/serializers.py:779` deletes `report_{rig_uuid}_{hours}` for `(24, 168, 720)`. Adding only the key suffix makes that a no-op (stale report after ingest), and the module imports neither `settings` nor `get_language`. | §5.3.1 now specifies `cache.delete_many([..._{lang} ...])` plus the import; §5.1/5.4/5.5, §6.3 and Phase 0 updated. |
| 2 | **JS uses display text as state.** `app-base.js` `toggleAllOwnerEmails()` compares `textContent === 'Show emails'` and rewrites the label. Translated labels break the toggle and restore English text. | §7.2 adds the data-attribute fix; Phase 2 includes it. |
| 3 | **Proposed cache test cannot fail today.** With empty `pl` catalogs `translation.override('pl')` still yields English labels, and `LocaleMiddleware` re-activates from cookie/Accept-Language during a request. | §10 split into key-isolation (Phase 0) and label-isolation (after catalogs), with the cookie set explicitly. |
| 4 | **JS scope undercounted.** 5 UI-bearing files (~50 strings), not 4/~30; plus inline JS in `vast_ai/report.html`, legend suffixes (`' Read'`, `' Write'`, `' RX'`, `' TX'`, `' Errors'`), and plural fragments (`Loading N charts…`). `makemessages -d djangojs` scans `.js` only. | §3.5 note, §6.7, §7.2, §7.7, Phases 3–4, §11, Phase T volume. |
| 5 | **`SHORT_DATETIME_FORMAT` loses seconds** in `pl`/`de`/`ru` and changes English output (`m/d/Y P`). | §7.7 Dates now uses the numeric `Y-m-d H:i:s` date filter. |
| 6 | **Hard-coded ` ago`** after `timesince`/`last_seen_short` in three templates (one is `_rig_table.html:50`, which the filter's own docstring invites), and **English inside `default:` filter arguments**, where a template tag cannot be placed. | §7.7 bullets with `{% with %}` + `{% blocktranslate %}` and `{% translate … as %}` + `default:var`. |
| 7 | **Number formatting bypasses the locale** in `gpu_filters` (`f'{v:.1f} TB'` shows `1.5` next to `floatformat`'s `1,5`). | New §7.8 (`number_format`), with the JS no-parsing check. |
| 8 | **Single-letter msgids collide.** `d`, `h`, `m`, `s` are extracted without context; a translators comment does not disambiguate. | §3.3 + §7.3 use `pgettext_lazy('short time unit', …)` / `msgctxt`. |
| 9 | **Count/reference errors.** "six traps" listed seven; report key cited at `:907` (actual `:906`, set at 910); §6.5 attributed all 43 `messages.*` calls to `accounts/views.py` (actual 37 + 5 `accounts/admin.py` + 1 `vast_ai/views.py`); `*/tests.py` are scanned by `makemessages`; `.mo` not marked binary. | Corrected; `--ignore` flags in §3.5; `.gitattributes` in §3.6. |
| 10 | **Language form lacked label and no-JS/keyboard path**; and `{% get_available_languages %}` runs `gettext()` over the native names — they must not enter the TSV. | §8 adds `sr-only` label + submit button and the native-names note; `base.html` no-`hx-boost` verified. |
| 11 | **Limitations were implicit** (UTC instants, agent error text, Vast.ai upstream data, admin model labels). | §6 "Accepted limitations" paragraph. |
| 12 | **Pre-existing bug found, not fixed here.** `vast_ai/views.py:79` catches `VastAIAccessDeniedError`, which lives in `vast_ai/services/api.py` but is missing from the `.services.api` import list (lines 12–18) → `NameError` (HTTP 500) whenever Vast.ai answers with access-denied. Phase 4 localizes that branch. | Tracked for a one-line `fix/vast-ai-access-denied-import` branch before Phase 4. |
| 13 | **Effort note.** `~540` units, and the 1–2 day Phase T estimate did not say it excludes native review. | ~550 units; caveat added under §11. |

Verified-unchanged claims: 29 template files; `pluralize` in exactly 5
templates; 8 display-only robust labels at `dashboard/views.py:1189–1198`; band
comparisons at 1367–1369; `chart_v_` invalidation is a version bump;
`MAX_ENTRIES=10000`; `JavaScriptCatalog` reads `LOCALE_PATHS`; lazy proxies are
picklable; `{% blocktranslate %}` output is not autoescaped.
