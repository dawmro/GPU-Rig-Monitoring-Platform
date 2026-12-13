# Vast.ai Dashboard — Implementation Plan

**Branch:** `plan/vast-ai-dashboard`  
**Based on:** `main` at `c845f78` (merged PR #242)  
**Target app:** New `vast_ai` Django application  
**Document reference:** `vast_ai_dashboard_agent_handoff.md`

---

## 1. Overview

This plan breaks down the Vast.ai Dashboard feature into discrete, verifiable steps. Each step produces a working increment that can be tested independently. The implementation follows the specification in the handoff document strictly — separate app, encrypted credentials, read-only API viewer, no Vast.ai data persisted in DB models.

---

## 2. Implementation Steps

### Phase 0: Project Setup & Configuration

| Step | Task | Deliverable | Verification |
|------|------|-------------|--------------|
| 0.1 | Add `cryptography` to project dependencies | Dependency added | `pip install cryptography` succeeds |
| 0.2 | Add `VAST_AI_ENCRYPTION_KEY` to `.env.example` with generation instructions | Updated `.env.example` | File contains new variable with generation comment |
| 0.3 | Add `VAST_AI_ENCRYPTION_KEY` loading to `settings.py` | Setting loaded from env | No startup crash when key missing; empty string default |
| 0.4 | Create `vast_ai` app with `manage.py startapp` | App skeleton created | `gpu_monitor/vast_ai/` exists with standard files |

### Phase 1: Core Models & Security (Credential Storage)

| Step | Task | Deliverable | Verification |
|------|------|-------------|--------------|
| 1.1 | Implement `vast_ai/services/security.py` | Encryption/decryption with Fernet | Unit tests pass: round-trip, blank rejection, missing key, malformed key, altered ciphertext |
| 1.2 | Implement `vast_ai/models.py` — `VastAIConnection` | One-to-One with User, encrypted token field | `makemigrations` creates single migration for `VastAIConnection` only |
| 1.3 | Add `vast_ai.apps.VastAiConfig` to `INSTALLED_APPS` | App registered | `manage.py check` passes |
| 1.4 | Create and apply migration | DB schema updated | `migrate` succeeds; no changes to `User` or `ApiKey` tables |

### Phase 2: Vast.ai API Client

| Step | Task | Deliverable | Verification |
|------|------|-------------|--------------|
| 2.1 | Implement `vast_ai/services/api.py` — `VastAIClient` | HTTP client with retry, timeout, error mapping | Unit tests: 401→AuthError, 429→RateLimit, 5xx→Unavailable, timeout, invalid JSON, success:false |
| 2.2 | Implement `validate_vast_ai_token()` | Validates via `/v0/users/current` | Returns safe fields only (id, email, balance); no ssh_key/sid |
| 2.3 | Implement `fetch_account_payloads()` | Orchestrates 4 GET calls | Returns dict with user, earnings, invoices, machines |

### Phase 3: Data Normalization & Reporting

| Step | Task | Deliverable | Verification |
|------|------|-------------|--------------|
| 3.1 | Implement `vast_ai/services/reporting.py` | `to_decimal`, `extract_machine_list`, `build_machine_earnings_index`, `build_report_context` | Unit tests with fixture data: sparse machines preserved, zero/false kept, nulls cleaned, earnings separated, invoice sign preserved, IDs normalized |
| 3.2 | Handle sensitive field redaction | `SENSITIVE_KEY_FRAGMENTS` filtering | ssh_key, sid, tokens never in rendered output |

### Phase 4: Profile Integration (Credential Management)

| Step | Task | Deliverable | Verification |
|------|------|-------------|--------------|
| 4.1 | Update `accounts/views.py` — add `update_vast_ai_token` & `remove_vast_ai_connection` actions | POST handlers merged with existing actions | Existing `change_password` & `update_power_settings` unchanged |
| 4.2 | Add Vast.ai section to `accounts/profile.html` | Form with token input, state badges, remove button | CSRF protected; token never prefilled; no token in HTML |
| 4.3 | Add `get_vast_ai_profile_state` helper | State detection without API calls | Profile page loads without Vast.ai HTTP request |

### Phase 5: Report View & Routing

| Step | Task | Deliverable | Verification |
|------|------|-------------|--------------|
| 5.1 | Create `vast_ai/urls.py` with `app_name='vast_ai'` | Route `''` → `report` | URL name `vast_ai:report` resolves |
| 5.2 | Update root `gpu_monitor/urls.py` — add `path('dashboard/vast-ai/', include('vast_ai.urls'))` | Route included | `/dashboard/vast-ai/` accessible |
| 5.3 | Implement `vast_ai/views.py` — `report()` view | All error states handled, period validation | 401→reconnect, 429→rate limit, 5xx→unavailable, encryption errors |
| 5.4 | Add navigation links in `base.html` (desktop + mobile) | Links to `{% url 'vast_ai:report' %}` | Visible in nav; correct URL |

### Phase 6: Report Template (UI)

| Step | Task | Deliverable | Verification |
|------|------|-------------|--------------|
| 6.1 | Create `vast_ai/templates/vast_ai/report.html` extending `base.html` | Uses `content` and `extra_js` blocks | No duplicate CDN loads; Tailwind utilities only |
| 6.2 | Implement tabbed layout: Overview, Machines, Earnings, Invoices, Account | Single page, client-side tabs | All sections render |
| 6.3 | Machine cards with spec groups, earnings separation, expandable raw data | Per spec §10.2 | Sparse machines shown; earn_hour/earn_day separate from historical average |
| 6.4 | Client-side search/filter/sort on machines | No API calls on interaction | JS in `extra_js` block; `json_script` for chart data |
| 6.5 | Earnings chart (Chart.js) with `json_script` | Daily earnings over selected period | Chart renders; no inline JS data |
| 6.6 | Error/empty states for all conditions | Per spec §12 table | Each state shows appropriate message |

### Phase 7: Testing

| Step | Task | Deliverable | Verification |
|------|------|-------------|--------------|
| 7.1 | `tests/test_security.py` | Encryption tests | All pass with mocked Fernet |
| 7.2 | `tests/test_api.py` | API client tests with `requests_mock` | All error mappings verified |
| 7.3 | `tests/test_reporting.py` | Normalization tests with fixture data | Edge cases covered (§14) |
| 7.4 | `tests/test_views.py` | View integration tests | Auth, redirect, error states, user isolation |
| 7.5 | `tests/fixtures.py` | Sample Vast.ai responses | Includes sparse machine, RTX 4090/5090 entries |
| 7.6 | Run full test suite | `python manage.py test vast_ai` + existing tests | No regressions in `accounts`, `dashboard`, `metrics_app` |

### Phase 8: Verification & Polish

| Step | Task | Deliverable | Verification |
|------|------|-------------|--------------|
| 8.1 | `python manage.py check` | No system check errors | Passes |
| 8.2 | `python manage.py makemigrations --check --dry-run` | No pending migrations | Passes |
| 8.3 | Manual smoke test per §15.7 | All 14 steps verified | Documented results |
| 8.4 | Verify monitoring agent still works | Existing `ApiKey` auth unchanged | Agent can ingest telemetry |
| 8.5 | Push branch to GitHub | Branch available for review | PR creatable |

---

## 3. File Inventory (New Files)

```
gpu_monitor/vast_ai/
├── __init__.py
├── apps.py
├── admin.py                  # Minimal or empty
├── models.py                 # VastAIConnection
├── urls.py
├── views.py
├── services/
│   ├── __init__.py
│   ├── security.py           # encrypt/decrypt, exceptions
│   ├── api.py                # VastAIClient, validate, fetch
│   └── reporting.py          # normalization, build_report_context
├── templates/
│   └── vast_ai/
│       ├── report.html
│       └── partials/
│           ├── _machine_card.html
│           ├── _earnings_panel.html
│           └── _invoice_list.html
└── tests/
    ├── __init__.py
    ├── test_security.py
    ├── test_api.py
    ├── test_reporting.py
    ├── test_views.py
    └── fixtures.py
```

**Modified existing files:**
- `gpu_monitor/gpu_monitor/settings.py` — add `VAST_AI_ENCRYPTION_KEY` loading
- `gpu_monitor/gpu_monitor/urls.py` — add vast_ai include
- `gpu_monitor/.env.example` — add encryption key with generation command
- `gpu_monitor/accounts/views.py` — add Vast.ai actions to `profile_view`
- `gpu_monitor/templates/accounts/profile.html` — add Vast.ai section
- `gpu_monitor/templates/base.html` — add nav links (desktop + mobile)

---

## 4. Key Design Decisions (Non-Negotiable)

1. **Separate app** — No Vast.ai code in `dashboard` or `accounts` models
2. **Encrypted credential only** — `VastAIConnection` stores only ciphertext + metadata
3. **No API response persistence** — Machines, earnings, invoices never saved to DB
4. **Dedicated encryption key** — `VAST_AI_ENCRYPTION_KEY` independent from `DJANGO_SECRET_KEY` and `API_KEY_LOOKUP_SECRET`
5. **Per-user isolation** — All queries scoped to `request.user`; no cross-user access
6. **Server-side API only** — Browser never calls Vast.ai directly
7. **Read-only v1** — No write/modify endpoints
8. **Tailwind/HTMX/Chart.js from base** — No duplicate CDN loads, no custom CSS classes
9. **Validation before save** — Token validated via `/v0/users/current` before encryption
10. **Reconnect after key rotation** — Replacement works without decrypting old ciphertext

---

## 5. Core Code Fragments (from Handoff Document)

These are the exact implementations to use. Do not deviate.

### 5.1 Exception Classes (`vast_ai/services/security.py`)

```python
from cryptography.fernet import Fernet, InvalidToken
from django.conf import settings


class VastAIEncryptionError(Exception):
    """Base exception for Vast.ai credential-encryption failures."""


class VastAIEncryptionNotConfigured(VastAIEncryptionError):
    """The required dedicated encryption key is missing or malformed."""


class VastAICredentialNeedsReconnect(VastAIEncryptionError):
    """Stored ciphertext cannot be decrypted with the configured key."""


def _get_fernet():
    key = getattr(settings, "VAST_AI_ENCRYPTION_KEY", "")
    if not key:
        raise VastAIEncryptionNotConfigured(
            "Vast.ai token encryption is not configured on this server."
        )

    try:
        return Fernet(key.encode("utf-8"))
    except (TypeError, ValueError) as exc:
        raise VastAIEncryptionNotConfigured(
            "The configured Vast.ai encryption key is invalid."
        ) from exc


def encrypt_api_token(plaintext: str) -> str:
    if not isinstance(plaintext, str) or not plaintext.strip():
        raise ValueError("A non-empty Vast.ai API token is required.")

    cipher = _get_fernet()
    return cipher.encrypt(plaintext.strip().encode("utf-8")).decode("ascii")


def decrypt_api_token(ciphertext: str) -> str:
    if not ciphertext:
        raise ValueError("No Vast.ai API token is stored.")

    cipher = _get_fernet()
    try:
        return cipher.decrypt(ciphertext.encode("ascii")).decode("utf-8")
    except (InvalidToken, UnicodeDecodeError, ValueError) as exc:
        raise VastAICredentialNeedsReconnect(
            "The stored Vast.ai token cannot be decrypted. Reconnect your account."
        ) from exc
```

### 5.2 Model (`vast_ai/models.py`)

```python
from django.conf import settings
from django.db import models

from .services.security import encrypt_api_token, decrypt_api_token


class VastAIConnection(models.Model):
    """Encrypted Vast.ai API credential for one platform user.

    No Vast.ai machine, earnings, invoice, or account response data is
    persisted by this model.
    """

    user = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="vast_ai_connection",
    )
    api_token_ciphertext = models.TextField(blank=True, default="")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    last_validated_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        verbose_name = "Vast.ai connection"
        verbose_name_plural = "Vast.ai connections"

    def __str__(self):
        return f"Vast.ai connection for user {self.user_id}"

    @property
    def has_stored_token(self):
        return bool(self.api_token_ciphertext)

    def set_api_token(self, plaintext: str) -> None:
        # Deliberately does not decrypt the previous ciphertext. This permits
        # replacing a credential after VAST_AI_ENCRYPTION_KEY was regenerated.
        self.api_token_ciphertext = encrypt_api_token(plaintext)

    def get_api_token(self) -> str:
        return decrypt_api_token(self.api_token_ciphertext)
```

### 5.3 Profile View Integration (`accounts/views.py` — merge into existing `profile_view`)

```python
from django.utils import timezone
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.shortcuts import render, redirect

from vast_ai.models import VastAIConnection
from vast_ai.services.security import (
    VastAIEncryptionNotConfigured,
)
from vast_ai.services.api import (
    VastAIAuthenticationError,
    VastAIAPIError,
    validate_vast_ai_token,
)
from audit.middleware import log_audit_event


@login_required
def profile_view(request):
    # Keep the existing POST action handling above/beside these branches.
    if request.method == "POST":
        action = request.POST.get("action")

        # Existing actions remain unchanged:
        # change_password
        # update_power_settings

        if action == "update_vast_ai_token":
            submitted_token = request.POST.get("vast_ai_token", "").strip()

            if not submitted_token:
                messages.error(
                    request,
                    "Enter a Vast.ai API token. Leave the field empty only "
                    "when you do not intend to replace the saved token.",
                )
            else:
                try:
                    # Performs GET /api/v0/users/current. Validate BEFORE
                    # replacing a working credential.
                    vast_user = validate_vast_ai_token(submitted_token)

                    connection, _created = VastAIConnection.objects.get_or_create(
                        user=request.user
                    )
                    connection.set_api_token(submitted_token)
                    connection.last_validated_at = timezone.now()
                    connection.save(update_fields=[
                        "api_token_ciphertext",
                        "last_validated_at",
                        "updated_at",
                    ])

                    log_audit_event(
                        request,
                        "vast_ai.credentials_updated",
                        "VastAIConnection",
                        connection.pk,
                        {},  # Never include token, ciphertext, or Authorization header.
                    )
                    messages.success(request, "Vast.ai account connected successfully.")

                except VastAIAuthenticationError:
                    messages.error(
                        request,
                        "Vast.ai rejected this token. The existing saved token was not changed.",
                    )
                except VastAIAPIError:
                    messages.error(
                        request,
                        "Could not validate the token with Vast.ai. Please try again later.",
                    )
                except VastAIEncryptionNotConfigured:
                    messages.error(
                        request,
                        "Vast.ai credential encryption is not configured on this server.",
                    )

        elif action == "remove_vast_ai_connection":
            connection = VastAIConnection.objects.filter(user=request.user).first()
            if connection:
                connection_id = connection.pk
                # Works even if old ciphertext cannot be decrypted.
                connection.delete()
                log_audit_event(
                    request,
                    "vast_ai.credentials_removed",
                    "VastAIConnection",
                    connection_id,
                    {},
                )
            messages.success(request, "Vast.ai connection removed.")

        # Existing profile behavior may render directly. Prefer POST/Redirect/GET
        # if the current profile implementation can be refactored safely.

    connection = VastAIConnection.objects.filter(user=request.user).first()
    vast_ai_state = "not_connected"
    last_validated_at = None

    if connection and connection.has_stored_token:
        last_validated_at = connection.last_validated_at
        try:
            connection.get_api_token()  # Decrypt only; do not call Vast.ai here.
            vast_ai_state = "credential_stored"
        except VastAIEncryptionNotConfigured:
            vast_ai_state = "server_encryption_unavailable"
        except VastAICredentialNeedsReconnect:
            vast_ai_state = "reconnect_required"

    return render(request, "accounts/profile.html", {
        "vast_ai_state": vast_ai_state,
        "vast_ai_last_validated_at": last_validated_at,
    })
```

**Implementation note:** Import `VastAICredentialNeedsReconnect` and catch it explicitly. In the remove branch, capture `connection_id = connection.pk` before deleting the row; deletion sets the in-memory model primary key to `None` on current Django versions.

### 5.4 Profile Template Section (`accounts/profile.html` — add after Power Settings section)

```django
<section class="bg-gray-800 border border-gray-700 rounded-lg p-4 md:p-6 mt-6">
    <div class="flex flex-wrap items-center justify-between gap-3 mb-4">
        <div>
            <h2 class="text-lg font-semibold text-white">Vast.ai Integration</h2>
            <p class="text-sm text-gray-400 mt-1">
                Connect your Vast.ai account to view your machines, earnings and invoices.
            </p>
        </div>

        {% if vast_ai_state == "credential_stored" %}
            <span class="px-2 py-1 rounded text-xs bg-green-900/50 text-green-300">Credential stored</span>
        {% elif vast_ai_state == "reconnect_required" %}
            <span class="px-2 py-1 rounded text-xs bg-yellow-900/50 text-yellow-300">Reconnect required</span>
        {% elif vast_ai_state == "server_encryption_unavailable" %}
            <span class="px-2 py-1 rounded text-xs bg-red-900/50 text-red-300">Server configuration issue</span>
        {% else %}
            <span class="px-2 py-1 rounded text-xs bg-gray-700 text-gray-300">Not connected</span>
        {% endif %}
    </div>

    {% if vast_ai_last_validated_at %}
        <p class="text-xs text-gray-500 mb-4">
            Last successfully validated: {{ vast_ai_last_validated_at|date:"Y-m-d H:i T" }}
        </p>
    {% endif %}

    <form method="post" action="{% url 'accounts:profile' %}" class="space-y-3">
        {% csrf_token %}
        <input type="hidden" name="action" value="update_vast_ai_token">

        <label for="vast-ai-token" class="block text-sm font-medium text-gray-300">
            Vast.ai API token
        </label>
        <input
            id="vast-ai-token"
            name="vast_ai_token"
            type="password"
            autocomplete="new-password"
            spellcheck="false"
            class="w-full bg-gray-900 border border-gray-700 rounded px-3 py-2 text-sm text-gray-100 focus:outline-none focus:ring-2 focus:ring-blue-500"
            placeholder="Enter a new Vast.ai API token"
            required
        >
        <p class="text-xs text-gray-500">
            The saved token is never displayed. Enter a new token to replace it.
            The monitoring-agent API keys listed elsewhere in this profile are unrelated.
        </p>

        <button type="submit"
                class="bg-blue-600 hover:bg-blue-700 text-white font-medium px-4 py-2 rounded text-sm transition-colors">
            Validate and save Vast.ai token
        </button>
    </form>

    {% if vast_ai_state != "not_connected" %}
        <form method="post" action="{% url 'accounts:profile' %}" class="mt-3"
              onsubmit="return confirm('Remove your Vast.ai connection?');">
            {% csrf_token %}
            <input type="hidden" name="action" value="remove_vast_ai_connection">
            <button type="submit"
                    class="bg-red-900/40 hover:bg-red-900/70 text-red-300 px-4 py-2 rounded text-sm transition-colors">
                Remove Vast.ai connection
            </button>
        </form>
    {% endif %}
</section>
```

**Critical:** Do not use `value="{{ decrypted_token }}"` or otherwise pre-fill the token. Do not add the token to HTML data attributes, JavaScript, query strings, hidden inputs, or browser storage.

### 5.5 Profile State Helper (optional but recommended)

```python
def get_vast_ai_profile_state(user):
    connection = VastAIConnection.objects.filter(user=user).first()
    if not connection or not connection.has_stored_token:
        return {"state": "not_connected", "last_validated_at": None}

    try:
        connection.get_api_token()
    except VastAIEncryptionNotConfigured:
        state = "server_encryption_unavailable"
    except VastAICredentialNeedsReconnect:
        state = "reconnect_required"
    else:
        state = "credential_stored"

    return {
        "state": state,
        "last_validated_at": connection.last_validated_at,
    }
```

Decrypting on the profile page is local cryptographic work; it does not issue a Vast.ai HTTP request. Do not validate remotely on every profile page view.

### 5.6 API Client (`vast_ai/services/api.py`)

```python
from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Any

import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry


API_BASE = "https://console.vast.ai/api"
DEFAULT_TIMEOUT = (5, 20)  # connect timeout, read timeout


class VastAIAPIError(Exception):
    """Safe base exception for upstream API failures."""


class VastAIAuthenticationError(VastAIAPIError):
    """Vast.ai rejected the supplied token (401/403)."""


class VastAIRateLimitError(VastAIAPIError):
    """Vast.ai rate limit was reached (429)."""


class VastAIUnavailableError(VastAIAPIError):
    """Network timeout or upstream 5xx failure."""


class VastAIResponseError(VastAIAPIError):
    """Unexpected or invalid API response."""


class VastAIClient:
    def __init__(self, token: str, timeout=DEFAULT_TIMEOUT):
        if not isinstance(token, str) or not token.strip():
            raise ValueError("A Vast.ai API token is required.")

        self.timeout = timeout
        self.session = requests.Session()
        self.session.headers.update({
            "Authorization": f"Bearer {token.strip()}",
            "Accept": "application/json",
            "User-Agent": "gpu-rig-monitoring-platform/vast-ai-dashboard",
        })

        retry = Retry(
            total=2,
            connect=2,
            read=1,
            status=2,
            backoff_factor=0.5,
            status_forcelist=(429, 500, 502, 503, 504),
            allowed_methods=frozenset({"GET"}),
            respect_retry_after_header=True,
            raise_on_status=False,
        )
        adapter = HTTPAdapter(max_retries=retry)
        self.session.mount("https://", adapter)

    def close(self):
        self.session.close()

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        self.close()

    def get_json(self, path: str, params: dict[str, Any] | None = None):
        # `path` is an application-controlled constant, never a user URL.
        url = f"{API_BASE}/{path.lstrip('/')}"
        try:
            response = self.session.get(
                url,
                params=params,
                timeout=self.timeout,
            )
        except requests.Timeout as exc:
            raise VastAIUnavailableError("Vast.ai request timed out.") from exc
        except requests.RequestException as exc:
            raise VastAIUnavailableError("Could not connect to Vast.ai.") from exc

        if response.status_code in (401, 403):
            raise VastAIAuthenticationError("Vast.ai rejected the saved token.")
        if response.status_code == 429:
            raise VastAIRateLimitError("Vast.ai rate limit reached. Try again shortly.")
        if response.status_code >= 500:
            raise VastAIUnavailableError("Vast.ai is temporarily unavailable.")
        if not response.ok:
            # Do not copy response body into end-user messages or logs; it may
            # contain account-specific information.
            raise VastAIResponseError(
                f"Vast.ai returned HTTP {response.status_code}."
            )

        try:
            payload = response.json()
        except ValueError as exc:
            raise VastAIResponseError("Vast.ai returned invalid JSON.") from exc

        if isinstance(payload, dict) and payload.get("success") is False:
            # HTTP 200 can still represent an API-level failure (notably invoices).
            raise VastAIResponseError("Vast.ai reported an unsuccessful API response.")

        return payload

    def get_current_user(self) -> dict:
        payload = self.get_json("v0/users/current")
        if not isinstance(payload, dict) or payload.get("id") is None:
            raise VastAIResponseError(
                "Vast.ai current-user response did not contain a user ID."
            )
        return payload

    def get_earnings(self, user_id: int | str, last_days: int) -> dict:
        if not 1 <= int(last_days) <= 365:
            raise ValueError("last_days must be between 1 and 365.")
        payload = self.get_json(
            f"v0/users/{int(user_id)}/machine-earnings",
            params={"last_days": int(last_days)},
        )
        if not isinstance(payload, dict):
            raise VastAIResponseError("Unexpected earnings response format.")
        return payload

    def get_latest_invoices(self, limit: int = 3) -> dict:
        if int(limit) < 1:
            raise ValueError("Invoice limit must be at least one.")
        now_epoch = int(datetime.now(timezone.utc).timestamp())
        filters = {"when": {"gte": 0, "lte": now_epoch}}
        payload = self.get_json(
            "v1/invoices",
            params={
                "select_filters": json.dumps(filters, separators=(",", ":")),
                "latest_first": "true",
                "limit": int(limit),
            },
        )
        if not isinstance(payload, dict) or not isinstance(payload.get("results", []), list):
            raise VastAIResponseError("Unexpected invoices response format.")
        return payload

    def get_machines(self, user_id: int | str) -> list[dict]:
        payload = self.get_json("v0/machines", params={"user_id": int(user_id)})
        if not isinstance(payload, dict):
            raise VastAIResponseError("Unexpected machines response format.")
        machines = payload.get("machines", [])
        if not isinstance(machines, list):
            raise VastAIResponseError("Machines response did not contain a list.")
        return [item for item in machines if isinstance(item, dict)]


def validate_vast_ai_token(token: str) -> dict:
    """Validate token via the current-user endpoint and return safe user fields."""
    with VastAIClient(token) as client:
        user = client.get_current_user()
    # Return only fields needed by profile/audit context. Never return ssh_key/sid.
    return {
        "id": user.get("id"),
        "email": user.get("email"),
        "balance": user.get("balance"),
    }


def fetch_account_payloads(token: str, last_days: int = 30) -> dict:
    """Fetch one fresh account report; this function does not persist responses."""
    with VastAIClient(token) as client:
        user = client.get_current_user()
        user_id = user["id"]
        earnings = client.get_earnings(user_id, last_days)
        invoices = client.get_latest_invoices(limit=3)
        machines = client.get_machines(user_id)

    return {
        "user": user,
        "earnings": earnings,
        "invoices": invoices,
        "machines": machines,
    }
```

**Notes for implementation:**
- Do not display the full `user` response. It may contain `ssh_key` and `sid`; use a safe allow-list.
- For error reporting, use the exception class to select a user-facing message. Do not return full upstream error bodies, request headers, or token-containing exception strings.
- Do not send Authorization headers to an HTTP logging middleware or APM tracer. If the project has request tracing, redact this header.
- Do not retry arbitrary methods. The first release is GET-only; the retry configuration is explicitly GET-only.
- Keep TLS verification enabled. Do not use `verify=False`.
- Ensure `response.json()` handles an empty response and invalid JSON.
- The client uses fixed paths. Do not expose a generic outbound request/proxy method to the browser.

### 5.7 Reporting Utilities (`vast_ai/services/reporting.py`)

```python
from decimal import Decimal, InvalidOperation


def to_decimal(value):
    if value is None or isinstance(value, bool):
        return None
    try:
        result = Decimal(str(value))
    except (InvalidOperation, ValueError, TypeError):
        return None
    return result if result.is_finite() else None


def extract_machine_list(payload):
    if not isinstance(payload, dict):
        raise ValueError("Machines payload must be an object.")
    records = payload.get("machines")
    if records is None:
        records = payload.get("results", [])
    if not isinstance(records, list):
        raise ValueError("Machines payload did not contain a list.")
    return [record for record in records if isinstance(record, dict)]


EARNING_COMPONENT_FIELDS = (
    "gpu_earn",
    "sto_earn",
    "bwu_earn",
    "bwd_earn",
)


def build_machine_earnings_index(earnings_payload, period_days):
    index = {}
    records = earnings_payload.get("per_machine", [])
    if not isinstance(records, list):
        return index

    for record in records:
        if not isinstance(record, dict):
            continue
        machine_id = record.get("machine_id", record.get("id"))
        if machine_id is None:
            continue

        known_values = []
        for field in EARNING_COMPONENT_FIELDS:
            value = to_decimal(record.get(field))
            if value is not None:
                known_values.append(value)

        # Do not turn an entirely absent set of components into zero revenue.
        if not known_values:
            continue

        total = sum(known_values, Decimal("0"))
        key = str(machine_id)
        if key in index:
            # Duplicate rows should be handled deliberately. For this API shape,
            # aggregate component totals rather than silently overwrite.
            index[key]["total"] += total
            index[key]["daily_average"] = (
                index[key]["total"] / Decimal(period_days)
            )
            index[key]["partial_components"] |= (
                len(known_values) != len(EARNING_COMPONENT_FIELDS)
            )
        else:
            index[key] = {
                "total": total,
                "daily_average": total / Decimal(period_days),
                "partial_components": (
                    len(known_values) != len(EARNING_COMPONENT_FIELDS)
                ),
            }

    return index


SENSITIVE_KEY_FRAGMENTS = {
    "token", "api_key", "authorization", "password", "secret",
    "ssh_key", "sid", "cookie", "credential", "private_key",
}
```

**Requirements:**
- Join earnings to machines by string-normalized `machine_id` and machine `id`
- Handle int/string ID representations
- Do not assume the earnings response has a record for every machine
- If there is no per-machine earnings record, display "No historical earnings data" rather than inventing `$0.00`
- If all component fields are absent/null, mark the result unavailable rather than treating unknown data as zero
- Preserve negative components if the API returns adjustments
- If one component is missing but other components are present, sum only known components and make the partial-data condition explicit if needed
- Do not double-count summary totals and `per_machine` totals

### 5.8 Report View (`vast_ai/views.py`)

```python
from django.contrib.auth.decorators import login_required
from django.shortcuts import render, redirect
from django.contrib import messages
from django.views.decorators.http import require_GET

from .models import VastAIConnection
from .services.security import (
    VastAIEncryptionNotConfigured,
    VastAICredentialNeedsReconnect,
)
from .services.api import (
    VastAIAuthenticationError,
    VastAIRateLimitError,
    VastAIUnavailableError,
    VastAIAPIError,
    fetch_account_payloads,
)
from .services.reporting import build_report_context


ALLOWED_PERIODS = {7, 30, 90, 365}


@login_required
@require_GET
def report(request):
    connection = VastAIConnection.objects.filter(user=request.user).first()

    if not connection or not connection.has_stored_token:
        messages.info(
            request,
            "Connect your Vast.ai account in your profile to view this dashboard.",
        )
        return redirect("accounts:profile")

    try:
        token = connection.get_api_token()
    except VastAIEncryptionNotConfigured:
        return render(request, "vast_ai/report.html", {
            "report_state": "encryption_unavailable",
            "report_error": "Vast.ai credential encryption is not configured on the server.",
        }, status=503)
    except VastAICredentialNeedsReconnect:
        return render(request, "vast_ai/report.html", {
            "report_state": "reconnect_required",
            "report_error": "Your saved Vast.ai credential needs to be entered again in your profile.",
        }, status=409)

    try:
        raw_period = request.GET.get("days", "30")
        try:
            period_days = int(raw_period)
        except (TypeError, ValueError):
            period_days = 30
        if period_days not in ALLOWED_PERIODS:
            period_days = 30

        payloads = fetch_account_payloads(token, last_days=period_days)
        context = build_report_context(payloads, period_days=period_days)
        context.update({
            "report_state": "ready",
            "selected_period_days": period_days,
            "last_validated_at": connection.last_validated_at,
        })
        return render(request, "vast_ai/report.html", context)

    except VastAIAuthenticationError:
        return render(request, "vast_ai/report.html", {
            "report_state": "invalid_credentials",
            "report_error": "Vast.ai rejected the saved token. Re-enter it in your profile.",
        }, status=401)
    except VastAIRateLimitError:
        return render(request, "vast_ai/report.html", {
            "report_state": "rate_limited",
            "report_error": "Vast.ai is rate limiting requests. Wait briefly before refreshing.",
        }, status=429)
    except VastAIUnavailableError:
        return render(request, "vast_ai/report.html", {
            "report_state": "upstream_unavailable",
            "report_error": "Vast.ai is temporarily unavailable. Try again later.",
        }, status=502)
    except VastAIAPIError:
        return render(request, "vast_ai/report.html", {
            "report_state": "api_error",
            "report_error": "Vast.ai returned an unexpected response. Try again later.",
        }, status=502)
```

### 5.9 Report Template Base (`vast_ai/templates/vast_ai/report.html`)

```django
{% extends "base.html" %}
{% load static %}

{% block title %}Vast.ai Dashboard{% endblock %}

{% block content %}
<div class="max-w-[95%] mx-auto">
    {# Vast.ai dashboard content #}
</div>
{% endblock %}

{% block extra_js %}
    {# Page-specific Chart.js and UI code only. #}
{% endblock %}
```

**Use the actual block names from the deployed `base.html`.** `Chart.js`, HTMX and Tailwind are already loaded by the owner's base template and should not be loaded again.

For Chart.js data:
```django
{{ earnings_chart|json_script:"vast-earnings-chart-data" }}
```

```javascript
const chartElement = document.getElementById("vast-earnings-chart-data");
if (chartElement && window.Chart) {
    const chartData = JSON.parse(chartElement.textContent);
    // Initialize chart from validated labels and numeric values.
}
```

Do not build JavaScript data by concatenating unescaped API strings into a script literal.

### 5.10 Machine Field Mapping (from §9.5)

| UI group | Machine API fields | Notes |
|---|---|---|
| Identity | `id`, `machine_id`, `hostname`, `geolocation`, `public_ipaddr` | Display ID even if hostname is missing. |
| GPU | `num_gpus`, `gpu_name`, `gpu_ram`, `total_flops`, `gpu_max_cur_temp`, `gpu_lanes`, `gpu_mem_bw`, `bw_nvlink`, `pci_gen`, `pcie_bw`, `cuda_max_good`, `gpu_occupancy` | Do not render absent values as `None`. |
| Host | `cpu_name`, `cpu_ram`, `cpu_cores`, `cpu_arch`, `mobo_name` | `cpu_cores` semantics can be logical threads in the sample; label neutrally as "CPU cores/threads (API)" until verified. |
| Network | `inet_up`, `inet_down`, `direct_port_count`, `public_ipaddr` | Retain API units and label them accurately. |
| Storage | `disk_name`, `disk_space`, `max_disk_space`, `alloc_disk_space`, `avail_disk_space`, `disk_bw`, `volume_total_size`, `volume_rented_size` | Do not assume fields are mutually arithmetically consistent. |
| Earnings | `earn_hour`, `earn_day` | Machine API reported values; separate from historical earnings average. |
| Availability | `listed`, `verification`, `start_date`, `end_date`, `duration`, `timeout`, `client_end_date` | Preserve `False` and `0`. Convert timestamps defensively. |
| Pricing | `listed_min_gpu_count`, `listed_gpu_cost`, `listed_storage_cost`, `listed_volume_cost`, `listed_inet_up_cost`, `listed_inet_down_cost`, `min_bid_price`, `bid_gpu_cost`, `credit_discount_max` | Confirm API units before adding unit labels. |
| Rentals | `current_rentals_running`, `current_rentals_running_on_demand`, `current_rentals_reserved`, `current_rentals_running_reserved`, `current_rentals_resident`, `current_rentals_on_demand`, `clients` | `clients` may contain renter-related details; summarize count/status and avoid exposing unnecessary personal information. |
| Reliability | `reliability2`, `sla_reliability_claim`, `sla_confidence`, `num_reports`, `num_recent_reports` | Treat ratio values at or below 1 as fractions only after confirming the field convention; sample `reliability2=0.995...` is a fraction. |
| Diagnostics | `vm_error_level`, `vm_error_msg`, `error_description`, `machine_maintenance`, `machine_notices`, `machine_notice` | Highlight non-empty errors/notices. |
| Software | `driver_version`, `cuda_max_good`, `kernel_version`, `ubuntu_version`, `vms_enabled`, `bid_image`, `bid_image_args`, `bid_image_args_str` | Keep long image arguments expandable. |
| Other | `hosting_type` and unknown future fields | Add to a sanitized raw-data fallback. |

**Unit conversions must be explicitly tested against the supplied sample and the API's actual semantics.** Earlier sample values suggest `gpu_ram` and `cpu_ram` are reported in MB and can be displayed as decimal GB (`MB / 1000`), but verify against the exact Vast.ai schema/real payload before locking the label. Do not silently treat MB as MiB or GB as GiB.

### 5.11 Error States (from §12)

| State | Meaning | User action |
|---|---|---|
| `not_connected` | No `VastAIConnection` or no ciphertext | Open profile and connect account |
| `encryption_unavailable` | Server encryption key missing/invalid | Administrator fixes environment configuration |
| `reconnect_required` | Stored ciphertext cannot be decrypted, e.g. key regenerated | User enters token again |
| `invalid_credentials` | Vast.ai returned 401/403 | User checks/replaces/revokes token |
| `rate_limited` | Vast.ai returned 429 | Wait and refresh later |
| `upstream_unavailable` | Timeout/network/5xx | Try again later |
| `api_error` | Unexpected response or API-level `success:false` | Show safe error, log safe diagnostics |
| `empty_machines` | API successfully returned no machines | Show an empty-state message |
| `partial_report` | Some endpoints succeeded but one failed | Prefer all-or-nothing for initial v1; optionally add clear per-panel errors later |

For v1, an all-or-nothing report is simpler and avoids presenting misleading totals when earnings or machines failed. If the agent chooses partial rendering, every affected panel must clearly identify which source failed and must not replace missing results with zero.

---

## 6. Dependencies

| Package | Purpose | Version Constraint |
|---------|---------|-------------------|
| `cryptography` | Fernet encryption | Latest compatible |
| `requests` | HTTP client | Already in project (verified in server_install.sh) |

**Installation:** Add `cryptography` to `gpu_monitor/deploy/server_install.sh` line 269-270 (the pip install command) AND manual `pip install cryptography` in development venv.

---

## 6. Environment Variables

| Variable | Required | Purpose |
|----------|----------|---------|
| `VAST_AI_ENCRYPTION_KEY` | Yes (for feature) | Fernet URL-safe base64 key (44 chars) |
| `API_KEY_LOOKUP_SECRET` | Yes (existing) | Unchanged — agent key HMAC secret |
| `DJANGO_SECRET_KEY` | Yes (existing) | Unchanged |

**Key generation:**
```bash
python -c "import base64,secrets; print(base64.urlsafe_b64encode(secrets.token_bytes(32)).decode())"
```

---

## 7. Testing Strategy

- **No live API calls in tests** — All HTTP mocked with `requests_mock` or `responses`
- **Fixture data** — Use provided sample payloads (sparse machine 158488, RTX 4090, RTX 5090)
- **Edge cases from §14** — Each numbered case has a corresponding test
- **Integration tests** — Verify Django auth, URL routing, CSRF, user isolation
- **Regression tests** — Run full existing suite (`accounts`, `dashboard`, `metrics_app`)

---

## 8. Acceptance Criteria (from handoff §16)

All must be ✅ before considering complete:

- [ ] `vast_ai` is a separate registered Django app
- [ ] Root URL exposes `/dashboard/vast-ai/` under `vast_ai:report`
- [ ] Existing routes unchanged and resolve correctly
- [ ] `VastAIConnection` is OneToOne with `AUTH_USER_MODEL`
- [ ] No changes to `accounts.ApiKey`, `API_KEY_LOOKUP_SECRET`, agent auth
- [ ] Token validated via `/v0/users/current` before save
- [ ] Token encrypted with dedicated `VAST_AI_ENCRYPTION_KEY` + Fernet
- [ ] Plaintext never stored, rendered, logged, or audited
- [ ] Replacing token preserves old on validation failure
- [ ] Replace/remove works after key rotation without decrypting old
- [ ] Missing/invalid encryption key doesn't break other apps
- [ ] Per-user connection lookup prevents cross-account access
- [ ] Earnings uses user_id from `users/current` + `last_days`
- [ ] Invoice call uses `select_filters.when`, `latest_first=true`, `limit=3`
- [ ] Machine call uses required `user_id` query param
- [ ] No Vast.ai payloads written to DB models
- [ ] Machine cards show all meaningful fields including `earn_hour`/`earn_day`
- [ ] Historical daily average separate from machine `earn_day`
- [ ] Zero/False preserved; null/empty handled cleanly
- [ ] Account `ssh_key`/`sid` not shown
- [ ] API data autoescaped; chart data via `json_script`
- [ ] Template extends `base.html`; Tailwind only; no duplicate CDN
- [ ] API errors, rate limits, empty states, reconnect states handled
- [ ] Automated tests pass with mocked responses
- [ ] Manual smoke test confirms no regression to rig ingestion or agent auth

---

## 9. Execution Order

**Must complete in order:** Phase 0 → 1 → 2 → 3 → 4 → 5 → 6 → 7 → 8

Each phase's verification must pass before starting the next. The user will review and approve the plan before implementation begins.

---

## 10. Questions for User Approval — RESOLVED

1. **Dependency management:** ✅ Add `cryptography` to `gpu_monitor/deploy/server_install.sh` line 269-270 AND manual `pip install` in venv
2. **Test runner:** ✅ Skip if causes problems (CREATEDB permission issue noted)
3. **Navigation placement:** ✅ Add link in both desktop + mobile nav, right after Transfer Keys
4. **Admin registration:** ✅ Register `VastAIConnection` in Django admin (read-only ciphertext)

---

## 11. Implementation Reference

**The authoritative specification is `vast_ai_dashboard_agent_handoff.md`.** This plan is a work-breakdown roadmap only. All class names, method signatures, constants, exception types, field names, API endpoints, template structures, and edge-case handling rules are defined in the handoff document. Implementation must follow the handoff exactly — this plan tracks *what* to build and *in what order*, not *how* to build each piece.

Key handoff sections to implement from directly:
- §6 — Credential architecture and security (models, encryption, exceptions)
- §7 — Profile-page integration (views, template)
- §8 — Vast.ai API integration (client, endpoints, validation)
- §9 — Report data normalization (reporting utilities)
- §10 — Earnings, invoices and machine presentation (template structure)
- §11 — Vast.ai report view (orchestration, error states)
- §12 — Error-state design (state machine)
- §13 — Testing plan (test cases, fixtures)
- §14 — Edge cases (50+ numbered cases)
- §15 — Operational setup (deployment steps)
- §16 — Acceptance criteria (definition of done)

---

**Next step:** Awaiting user approval to proceed with Phase 0 implementation.