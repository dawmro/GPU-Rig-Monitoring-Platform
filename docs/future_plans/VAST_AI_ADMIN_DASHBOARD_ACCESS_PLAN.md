# Plan: Admin access to other users' Vast.ai dashboards

Status: **implemented on this branch** (`plan/vast-ai-admin-user-switching`)
Branch: `plan/vast-ai-admin-user-switching` — one commit per decision D1–D7
(see §15 implementation log).
Target page: `/dashboard/vast-ai/` (`gpu_monitor/vast_ai/views.py::report`,
template `gpu_monitor/vast_ai/templates/vast_ai/report.html`)

## 1. Goal

Today `/dashboard/vast-ai/` always uses the signed-in user's own encrypted
Vast.ai API token. An admin (`is_staff`) has no way to see another user's
machines, earnings, account or invoices, so helping a user diagnose machine
problems means asking them for screenshots.

After this change, a staff user opening `/dashboard/vast-ai/` sees a user
selector at the top of the page listing every user that has a saved Vast.ai API
key. Choosing a user makes the whole dashboard (Overview, Machines, Earnings,
Invoices, Account, period filters) render from **that user's stored token**,
server-side. The token is never sent to the browser and never displayed.

Non-staff users keep the current behaviour unchanged.

## 2. What exists today (code map)

| Layer | File | Relevant behaviour |
|---|---|---|
| URL | `vast_ai/urls.py` | `path("", views.report, name="report")`, mounted at `/dashboard/vast-ai/` |
| View | `vast_ai/views.py::report` | `@never_cache @login_required @require_GET`. Loads `VastAIConnection.objects.filter(user=request.user).first()`; if missing or no token → redirect to `accounts:profile`. Decrypts token, calls `fetch_account_payloads(token, last_days)`, `build_report_context(...)`, renders `report.html` with `report_state` in `ready` / `encryption_unavailable` / `reconnect_required` / `invalid_credentials` / `insufficient_permissions` / `rate_limited` / `upstream_unavailable` / `api_error`. |
| Model | `vast_ai/models.py::VastAIConnection` | `OneToOneField(user)`, `api_token_ciphertext`, `last_validated_at`, `has_stored_token`, `get_api_token()`. |
| Service | `vast_ai/services/api.py` | `fetch_account_payloads(token, last_days)` performs four GETs: `users/current`, `users/{id}/machine-earnings`, `v1/invoices`, `v0/machines`. Typed exceptions mapped to report states in the view. |
| Service | `vast_ai/services/reporting.py` | `build_report_context(payloads, period_days)` — pure transformation; no user or request access. Unchanged by this feature. |
| Service | `vast_ai/services/security.py` | Fernet encrypt/decrypt of the per-user token; raises `VastAIEncryptionNotConfigured` / `VastAICredentialNeedsReconnect`. |
| Template | `vast_ai/templates/vast_ai/report.html` | `{% extends "base.html" %}`. Message block → `{% if report_state != "ready" %}` error card → header (title + `safe_user.email` + period select + Refresh) → 4 tabs. Period select is a plain GET form with `name="days"`, auto-submit via `onchange`. |
| Tests | `vast_ai/tests/test_views.py` | View-level tests with mocked `fetch_account_payloads`; test client + `force_login`. |
| Audit | `audit/middleware.py::log_audit_event(request, action, target_type, target_id, metadata)` | Attaches one event to `request._audit_event` (single slot). |

No model change and no migration are needed: the data required is already in
`VastAIConnection`.

## 3. Proposed user experience

### 3.1 Staff, with another user selected

```
Vast.ai Dashboard                                    [ Period: 30 days v ] [Refresh]
------------------------------------------------------------------------------
Admin view  [ Viewing Vast.ai account of: ▾ alice@example.com            ]
            You are viewing alice@example.com's Vast.ai account (read-only).
            [ Back to my account ]
------------------------------------------------------------------------------
Overview | Machines | Earnings | Invoices | Account
...
```

- The selector sits above the tabs (and above the error card when the target
  token is broken), because switching users must stay possible in every state.
- The header block (`safe_user.email`, balance) continues to show the Vast.ai
  account data returned for the selected token.
- An amber "Admin view" banner makes it unmistakable whose account is on
  screen; `Back to my account` links to `/dashboard/vast-ai/` with the current
  period preserved.
- `Refresh` already reloads the current URL, so the selection survives it.
- The period select must carry the selected `user_id` as a hidden field, and
  the user select must carry `days` as a hidden field, so switching either one
  does not reset the other.

### 3.2 Staff, no other user selected

- The staff user's own connection is used, exactly as today. The first selector
  option is `My account (email)` (value `""`), shown only when the staff user
  actually has a stored token; that user is not repeated as a list row.
- If the staff user has no own Vast.ai key, the page does **not** redirect to
  the profile: it renders the selector with an empty-state message ("Select a
  user with a connected Vast.ai API key..."). This is the common case for the
  admin who only wants to inspect users; the placeholder option is
  `Select user...` in that case.
- Users are labelled by platform account email only. Vast.ai account email is
  not persisted anywhere; fetching it for the selector would cost one API call
  per user, so it is not shown in the list (it is still shown on the dashboard
  header after selection).

### 3.3 Non-staff

Unchanged: no selector in the DOM, `user_id` query parameter ignored, no
connection → redirect to `accounts:profile`.

## 4. URL contract

`GET /dashboard/vast-ai/?user_id=<platform user id>&days=<1|7|30|90|365>`

| Case | Result |
|---|---|
| no `user_id` (or empty) | own connection, current behaviour |
| `user_id` non-integer | ignored → own connection (same lenient handling as `days`) |
| `user_id` = own id (staff) | own connection, `is_admin_view = False` |
| `user_id` = other user with a stored token, staff | that user's connection, `is_admin_view = True` |
| `user_id` = other user, non-staff | parameter ignored → own connection |
| `user_id` = unknown user, or user without a stored token | `404` |
| `days` invalid | `30` (existing behaviour) |

The selection is **stateless**: it lives only in the query string. Nothing is
written to the session, so a regular user cannot inherit an admin's selection,
and the admin cannot accidentally leave the page "stuck" on another account.

## 5. View changes (`vast_ai/views.py`)

Keep `report()` as the only view. Add private helpers; no new URLs needed.

```python
def _connected_connections():
    return (
        VastAIConnection.objects.filter(user__is_active=True)
        .exclude(api_token_ciphertext="")
        .select_related("user")
        .order_by("user__email")
    )


def _resolve_connection(request):
    """Return (connection | None, viewed_user | None, is_admin_view)."""
    own = VastAIConnection.objects.filter(user=request.user).first()

    if not request.user.is_staff:
        return own, request.user, False

    raw_user_id = request.GET.get("user_id", "").strip()
    try:
        target_id = int(raw_user_id)
    except (TypeError, ValueError):
        return own, request.user, False

    if target_id == request.user.id:
        return own, request.user, False

    connection = get_object_or_404(
        _connected_connections(), user_id=target_id
    )
    return connection, connection.user, True
```

`get_object_or_404` on the filtered queryset gives the 404 for unknown users
and users without a token in one place.

A second helper builds the selector context and is merged into **every**
`render()` call (all state branches), so the selector never disappears:

```python
def _selector_context(request, own_connection, viewed_connection, is_admin_view):
    if not request.user.is_staff:
        return {}

    return {
        "admin_user_options": list(_connected_connections()),
        "admin_own_connected": bool(own_connection and own_connection.has_stored_token),
        "viewed_user": viewed_connection.user if viewed_connection else None,
        "viewed_user_id": viewed_connection.user_id if is_admin_view else None,
        "is_admin_view": is_admin_view,
    }
```

`_resolve_connection` therefore returns `(connection, own_connection, viewed_user,
is_admin_view)` so the selector can list `My account` only when the staff user
actually has a key. The important invariant: `user_id` is honoured only for
`is_staff` and only after a per-request permission check.

Flow inside `report()`:

1. `connection, viewed_user, is_admin_view = _resolve_connection(request)`
2. If no connection / no token:
   - non-staff → existing redirect to `accounts:profile` with message.
   - staff → render `report.html` with `report_state = "no_connection"` and the
     selector context (200), no profile redirect.
3. Decrypt `connection.get_api_token()`; existing `encryption_unavailable` (503)
   and `reconnect_required` (409) states are kept, with selector context merged.
4. Fetch payloads for the resolved connection; existing exception → state
   mapping is unchanged; selector context merged in each branch.
5. `ready`: add `last_validated_at = connection.last_validated_at`, selection
   context, and `viewed_user`. When `is_admin_view` and the cache key
   `vastai_admin_view:{admin_id}:{target_id}` is new (15 min TTL), call
   `log_audit_event(request, "vastai.admin_view", "VastAIConnection", connection.pk,
   {"viewed_user_id": viewed_user.pk, "viewed_user_email": viewed_user.email})`.

Audit throttling uses the existing `CACHES` configuration and `cache.add()`
(atomic, no read-modify-write). If the cache backend is unavailable the view
must still render — wrap the audit helper in `try/except Exception` and log a
warning, never fail the page.

## 6. Template changes (`report.html`)

1. Insert the staff block directly after the messages block, before
   `{% if report_state != "ready" %}` — it must render in error states too:

```html
{% if user.is_staff %}
<div class="bg-gray-800 border border-gray-700 rounded-lg p-4 mb-4">
    <form method="get" class="flex flex-wrap items-end gap-3">
        <input type="hidden" name="days" value="{{ selected_period_days|default:30 }}">
        <label for="vast-ai-user" class="text-sm text-gray-300">
            {% translate "Viewing Vast.ai account of:" %}
        </label>
        <select id="vast-ai-user" name="user_id" onchange="this.form.submit()"
                class="bg-gray-800 border border-gray-600 rounded px-3 py-1.5 text-sm text-white
                       focus:outline-none focus:ring-2 focus:ring-blue-500">
            {% if admin_own_connected %}
                <option value="" {% if not is_admin_view %}selected{% endif %}>
                    {% translate "My account" %} ({{ user.email }})
                </option>
            {% else %}
                <option value="" {% if not is_admin_view %}selected{% endif %}>
                    {% translate "Select user..." %}
                </option>
            {% endif %}
            {% for connection in admin_user_options %}
                <option value="{{ connection.user_id }}"
                        {% if is_admin_view and connection.user_id == viewed_user_id %}selected{% endif %}>
                    {{ connection.user.email }}
                </option>
            {% endfor %}
        </select>
        <noscript><button type="submit">{% translate "View" %}</button></noscript>
    </form>
    {% if is_admin_view %}
        <p class="mt-3 text-sm text-amber-300">
            {% blocktranslate with email=viewed_user.email %}Admin view — you are looking at {{ email }}'s Vast.ai account. The page is read-only.{% endblocktranslate %}
        </p>
        <a href="{% url 'vast_ai:report' %}{% if selected_period_days %}?days={{ selected_period_days }}{% endif %}"
           class="inline-block mt-2 text-sm text-blue-400 hover:text-blue-300 underline">
            {% translate "Back to my account" %}
        </a>
    {% endif %}
</div>
{% endif %}
```

2. Period form (line ~49): add
   `{% if is_admin_view %}<input type="hidden" name="user_id" value="{{ viewed_user_id }}">{% endif %}`.
3. Empty/`no_connection` state: the existing non-ready card text comes from
   `report_error`; for staff with no own token it reads "Select a user with a
   connected Vast.ai API key to view their dashboard." and the selector above
   it stays usable.
4. No JS framework, no HTMX swap: the page is fully server-rendered and
   `@never_cache` stays in place. A plain GET form matches the existing period
   select and keeps the view URL-addressable (bookmarkable, works with
   Refresh, no JS required).
5. `floatformat`/date formatting inside tabs already follows the selected
   payload; nothing else in the 1508-line template needs a change. Verify the
   machine-detail links / any `data-*` attributes do not embed the current
   user's identity.

## 7. Security & privacy

- **Authorisation is per request** and only `is_staff` (matching the rest of
  the project: `dashboard/views.py`, `accounts/views.py::admin_transfer_keys`,
  `base.html` staff nav). Non-staff requests ignore `user_id` entirely — the
  selector is not even rendered for them.
- **No token exposure**: the target's token is decrypted only in server memory,
  used for outbound calls, never put in context, never logged. `safe_user`
  keeps its current whitelist of fields; machine cards keep
  `sanitize_machine_payload`.
- **Read-only**: the vast_ai app has no write endpoints, so an admin cannot
  change a user's Vast.ai account through this page.
- **Auditability**: each admin view of another user's account writes one
  `AuditLog` event (throttled to one per admin+target per 15 min) so the admin's
  access is visible in the Activity log.
- **Failure isolation**: a target token that cannot be decrypted (409) or lacks
  permissions (403) renders the normal state card with the selector still
  available; the error message must name the viewed account, not the admin's
  own, so the admin is not misled. One staff user's broken key never affects
  another request.
- **Revocation**: if a user removes their Vast.ai key while an admin has the
  page open, the next request returns 404 / selector drops the user; the stale
  selection cannot keep working.
- **Privacy note**: staff can already see all rigs and API-key metadata for all
  users in this project; this extends that trust to Vast.ai data. If any user
  opt-out is wanted later, add a `VastAIConnection.admin_viewable` flag, but it
  is not part of this change.

## 8. i18n

Repo convention (`docs/I18N.md`): `i18n/ui_strings.tsv` is the source of truth;
never hand-edit `.po`. New literals (check the TSV first for reuse of
`My account`, `Select user...`, `View`):

- `Viewing Vast.ai account of:`
- `Select user...` (reused from the transfer-keys page)
- `My account`
- `View`
- `Back to my account`
- `Admin view — you are looking at %(email)s's Vast.ai account. The page is read-only.`
- `Select a user with a connected Vast.ai API key to view their dashboard.`

Add `pl` / `de` / `ru` translations per `i18n/glossary.md`, then:

```bash
python3 scripts/i18n_build_po.py && \
python3 scripts/i18n_catalog.py check && \
python3 scripts/i18n_catalog.py compile
```

Commit generated `.po` and `.mo`. Do not put `|` or markup inside translated
strings.

## 9. Tests

New module `gpu_monitor/vast_ai/tests/test_admin_view.py` (keeps `test_views.py`
focused on the existing contract). Pattern: `TestCase` + `client.force_login`,
`patch("vast_ai.views.fetch_account_payloads")`, real `VastAIConnection` rows
with `set_api_token(...)`.

Must cover:

1. Non-staff user with `?user_id=<other>` still gets their own account: the
   token passed to `fetch_account_payloads` is their own, and the response
   contains no selector markup.
2. Staff user with `?user_id=<other>` gets the other user's token passed to
   `fetch_account_payloads`; `is_admin_view` is True; the rendered page contains
   the selector and the target's email (banner).
3. Staff with own connection and no `user_id` sees own data and a selector that
   includes both accounts; `is_admin_view` is False.
4. Staff without own connection sees the selector shell (200, `no_connection`
   state), **no redirect** to the profile; non-staff without connection still
   redirects to `/accounts/profile/`.
5. `user_id` equal to the staff user's own id behaves as own view.
6. `user_id` unknown → 404; `user_id` of a user whose connection has no stored
   token → 404; non-numeric `user_id` → own view.
7. `days` and `user_id` are preserved across each other's forms: rendered HTML
   contains hidden `user_id` in the period form (staff viewing another user) and
   hidden `days` in the selector form; `?user_id=X&days=7` sends `last_days=7`.
8. Target connection errors stay target-scoped: decrypt failure (409),
   `VastAIAuthenticationError` (401), `VastAIAccessDeniedError` (403),
   `VastAIRateLimitError` (429) all render the selector and the target's user id.
9. `fetch_account_payloads` is never called with a non-staff user's request
   carrying someone else's id.
10. Audit: one `AuditLog` row with `action="vastai.admin_view"` and target
    metadata on first staff view of another user; a second view inside the
    cache window does not create a second row; own view creates none.
11. Selector lists only connections with a stored token, excludes inactive
    users if `user__is_active` filtering is applied, ordered by email.
12. i18n: new msgids present in the TSV and all three `.po` files;
    `i18n_catalog.py check` passes.

Existing tests in `test_views.py` must keep passing unchanged (the non-staff
paths and all state codes are untouched).

## 10. Files expected to change

| File | Change |
|---|---|
| `gpu_monitor/vast_ai/views.py` | `_connected_connections`, `_resolve_connection`, `_selector_context`, audit helper; merge selector context into every render branch; staff `no_connection` state |
| `gpu_monitor/vast_ai/templates/vast_ai/report.html` | Staff selector block, hidden `user_id` in period form, admin banner + back link |
| `gpu_monitor/vast_ai/tests/test_admin_view.py` | New test module (§9) |
| `i18n/ui_strings.tsv` | New msgids + pl/de/ru |
| `gpu_monitor/locale/{pl,de,ru}/LC_MESSAGES/django.{po,mo}` | Regenerated via scripts |
| `docs/future_plans/VAST_AI_ADMIN_DASHBOARD_ACCESS_PLAN.md` | This plan (status updated to implemented on the implementation branch) |

No migration, no model change, no API client change, no URL change.

## 11. Edge cases

- Staff selects a user that is inactive or has removed their key → 404, and the
  selector no longer lists them; the admin can navigate back to
  `/dashboard/vast-ai/`.
- Staff has no own key and bookmarks `?user_id=...` → works; bookmark without
  `user_id` → selector shell.
- Target account has zero machines → same empty-states as today (`machine_count
  = 0`), selector still present.
- Staff opens their own `user_id` link → banner suppressed, period form has no
  hidden `user_id`.
- Target token is valid but was created with narrower Vast.ai permissions →
  403 `insufficient_permissions` card, selector stays usable.
- Long user list (many connected users) → the select is a native `<select>`,
  no pagination needed at expected scale; server query is one `select_related`
  join.
- Two staff viewing the same target concurrently → independent requests, no
  shared state, no session writes.
- `days` tampered (`?days=abc`) → falls back to 30 as today.

## 12. Decisions to confirm

| # | Decision | Recommendation |
|---|---|---|
| D1 | Who counts as "admin": `is_staff` or `is_superuser`? | `is_staff` — the project gates the transfer-keys page and staff nav on `is_staff`; it also matches "admin" in the profile badge. |
| D2 | Selector submit mechanism: plain GET full-page reload vs HTMX partial swap of the tab content. | Plain GET form. It matches the existing period select, keeps the selection in the URL (bookmark/refresh/back work), and the report template is one large block with inline chart JS that is not split into partials. |
| D3 | Admin with no own Vast.ai key and no selection. | Render the selector shell with a message (200) instead of the current redirect to `accounts:profile`. |
| D4 | `user_id` unknown or user without token. | 404 (single `get_object_or_404` on the connected-users queryset) — simple, no ambiguous empty page. Alternative: redirect to the base page with an info message. |
| D5 | Audit trail for admin views. | Log `vastai.admin_view` to `AuditLog`, throttled to one row per admin+target per 15 minutes via `cache.add`. Alternative: log every request (noisy) or none. |
| D6 | Own account in the selector. | First option `My account (email)` (value `""`) when the staff user has a stored key; the self row is removed from the list; `Select user...` placeholder only when there is no own key. |
| D7 | Option label for users. | Platform email only; the own entry is labelled `My account (email)` (no separate `(you)` marker). Vast.ai account email is not stored and appears only in the dashboard header after selection. |

## 13. Out of scope

- Letting staff enter or replace another user's Vast.ai token.
- An "all users" aggregate Vast.ai report or cross-user comparison.
- Persisting selected user in session, or per-admin favourites.
- Vast.ai data caching or background collection.
- Any change to the Vast.ai API client, agent API, encryption scheme or
  `sync_to_opt.sh`.
- A user-level opt-out flag for admin visibility.

## 14. Verification checklist

```bash
# backend tests (project uses Django test runner or pytest)
/opt/gpu_monitor/venv/bin/python gpu_monitor/manage.py test vast_ai \
  || /opt/gpu_monitor/venv/bin/python -m pytest gpu_monitor/vast_ai/tests

# i18n
python3 scripts/i18n_catalog.py check

# Django checks
python3 gpu_monitor/manage.py check
```

Manual check with two accounts (one staff, one regular with a Vast.ai key):

- staff → `/dashboard/vast-ai/` sees selector; switching changes machines,
  earnings, invoices, account and balance; period survives the switch; Refresh
  keeps the selection.
- banner names the viewed user; `Back to my account` returns to own data.
- non-staff sees no selector and cannot reach another account by editing
  `?user_id=`.
- error states (bad token on the target) still show the selector.
- PL/DE/RU render the new labels with translated strings; no layout overflow
  of the selector bar at mobile width.
- Activity log shows the admin view event once per 15-minute window.
## 15. Implementation log

Seven commits on `plan/vast-ai-admin-user-switching`, one per decision:

| Commit | Decision | Summary |
|---|---|---|
| D1 | access gate | `_connected_connections` / `_resolve_connection`: staff-only `user_id` selection, stateless, connected users only |
| D2 | selector UI | staff selector GET form, admin banner, hidden `user_id` / `days` preservation, i18n strings |
| D3 | no own key | staff without a personal key get the selector shell (`report_state="no_connection"`, 200) instead of a profile redirect |
| D4 | 404 | unknown, inactive or token-less `user_id` returns 404 via `get_object_or_404(_connected_connections())` |
| D5 | audit | `vastai.admin_view` AuditLog event, throttled per admin+target by `cache.add`, cache failure degrades to unthrottled logging |
| D6 | own account | leading `My account` option (value `""`) only when the staff user has a stored token; self row excluded; placeholder otherwise |
| D7 | labels | platform email labels (never username / Vast.ai email); own entry shown as `My account (email)` |

Tests: `gpu_monitor/vast_ai/tests/test_admin_view.py` (Django `TestCase`,
no pytest dependency, since pytest is not installed in the deploy venv) plus
`gpu_monitor.tests_i18n`. The pre-existing `test_views.py` / `test_api.py`
modules use pytest fixtures and cannot run under the deploy venv; they were
already stale on `main` and were not modified by this branch.
