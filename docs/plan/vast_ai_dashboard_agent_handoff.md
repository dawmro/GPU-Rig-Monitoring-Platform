# Vast.ai Dashboard — Architecture & Implementation Handoff

**Target project:** `GPU-Rig-Monitoring-Platform/gpu_monitor/`  
**Target Django app:** new, independent `vast_ai` application  
**Audience:** external implementation agent working in the deployed Django development environment  
**Implementation scope:** read-only Vast.ai account dashboard, per-user credentials managed from the existing account profile  
**Document status:** implementation specification; verify the live branch and settings before modifying files

---

## 1. Executive summary

Implement Vast.ai monitoring as a **separate Django application** inside the existing `GPU-Rig-Monitoring-Platform` project. Do not merge Vast.ai API code into the existing `dashboard` application, and do not change the existing monitoring-agent API-key authentication.

Each platform user may connect their own Vast.ai account. The user enters a Vast.ai API token in the existing profile page. The token is validated against Vast.ai, encrypted using Fernet and a dedicated environment secret named `VAST_AI_ENCRYPTION_KEY`, and stored in a small `VastAIConnection` model owned by the new `vast_ai` app.

The report view decrypts that user's token and makes server-side GET requests to the Vast.ai API. It displays the current account, earnings, latest three invoice transactions, and all machines. **Vast.ai machine, earnings, invoice, and account response data must not be persisted in application database models.** The encrypted credential and minimal connection metadata are the only intended database records.

The app shares the existing Django authentication, `base.html`, Tailwind, HTMX and Chart.js infrastructure. It does not need another deployment, microservice, frontend framework, or changes to the existing rig telemetry models.

### Core design decisions

1. New app: `vast_ai`.
2. New model: `VastAIConnection`, one-to-one with the existing custom user model.
3. Credential purpose and naming must be unambiguous: call this a **Vast.ai API token**, never the monitoring-agent API key.
4. New secret: `VAST_AI_ENCRYPTION_KEY`, independent from `DJANGO_SECRET_KEY` and `API_KEY_LOOKUP_SECRET`.
5. Encryption: `cryptography.fernet.Fernet`.
6. Existing `accounts.ApiKey` and its HMAC-SHA256 + Argon2 flow remain unchanged.
7. Existing `dashboard` views and routes remain unchanged.
8. Initial Vast.ai report is read-only and uses GET endpoints only.
9. Do not store Vast.ai response payloads, machine snapshots, earnings history, or invoices in database models.
10. UI extends the existing `base.html` and uses Tailwind utility classes; do not duplicate the base template's CDN scripts or add custom component CSS classes.

---

## 2. Feasibility review against the existing project

The proposed integration is technically straightforward and compatible with the supplied project structure.

### 2.1 Existing root URL configuration

The main project currently includes the three existing apps at the root:

```python
from django.contrib import admin
from django.urls import path, include

urlpatterns = [
    path('admin/', admin.site.urls),
    path('', include('accounts.urls')),
    path('', include('metrics_app.urls')),
    path('', include('dashboard.urls')),
]
```

Add a namespaced include for the new app. No existing include needs to be removed or changed:

```python
urlpatterns = [
    path('admin/', admin.site.urls),
    path('', include('accounts.urls')),
    path('', include('metrics_app.urls')),
    path('', include('dashboard.urls')),
    path('dashboard/vast-ai/', include('vast_ai.urls')),
]
```

The route will be `/dashboard/vast-ai/` and the URL name will be `vast_ai:report`.

### 2.2 Existing dashboard app

The supplied `dashboard/views.py` is already a substantial module. It contains rig views, HTMX endpoints, caching helpers, metric builders and report calculations. It imports the existing `Rig`, `LatestSnapshot`, `GPUMetric`, storage/network metrics, and audit helpers. Vast.ai has a different external data source and different semantics; keeping it separate avoids coupling an external billing/hosting integration to telemetry received from GPU agents.

Do not add Vast.ai API client code to `dashboard/views.py`. Do not modify `_fetch_rig_metrics`, `_build_report_context`, the existing rig status logic, or the existing HTMX polling endpoints for this integration.

### 2.3 Existing accounts app and custom user model

The supplied custom user model currently contains:

- unique `email` and email-based login;
- `is_admin`;
- `electricity_rate_kwh`;
- the existing `ApiKey` model for monitoring-agent credentials.

Do **not** add the Vast.ai token to `User` and do not reuse `ApiKey`. Use a separate model in `vast_ai` with `settings.AUTH_USER_MODEL` as its relationship target. This keeps credential domains separate and avoids modifying the existing custom user model or the agent-key authentication code.

The supplied `accounts.views.profile_view()` uses an `action` field to distinguish profile operations such as password changes and electricity settings. Add separate Vast.ai actions to that view while preserving existing actions. Add a dedicated form section in `accounts/profile.html`.

### 2.4 Existing base template

The supplied base template already loads:

- HTMX 2.0.4;
- Tailwind CDN;
- Chart.js 4.4.0;
- the platform's shared JavaScript.

The Vast.ai report template must extend `base.html`. Do not reload these libraries in the report template. Use the existing `content` and `extra_js` blocks (verify the exact block names in the live base template before coding). Use Tailwind utility classes consistent with the supplied rig-detail page. Do not create a second standalone HTML document.

### 2.5 Data persistence requirement

The Vast.ai dashboard is a live API viewer. Do not add models for machines, earnings, invoices, per-day earnings, contracts, or API responses. The only required model is a credential connection record plus minimal metadata.

Django migrations are still required for the new credential model. That is not persistence of Vast.ai collected data; it is persistence of the encrypted credential and connection metadata.

---

## 3. Scope and non-goals

### 3.1 Version 1 scope

The first implementation should provide:

- connection management in the existing user profile;
- token validation before storage;
- per-user encrypted credential storage;
- current Vast.ai user/account details;
- current balance and earnings summary;
- earnings breakdown and per-day trend;
- earnings by machine;
- the latest three invoice/billing transactions;
- detailed cards for all machines returned by the machine endpoint;
- filtering/search/sorting on the machine list in the browser;
- manual refresh and selectable earnings lookback period (7, 30, 90, 365 days);
- useful states for missing credentials, invalid credentials, upstream errors, rate limits, and empty results;
- tests that mock Vast.ai API responses and do not need a real token.

### 3.2 Explicit non-goals for version 1

Do not implement these unless separately requested:

- writing/modifying listings, bids, machine settings, invoices or any Vast.ai resources;
- persistent local earnings or machine history;
- profitability/accounting claims based on unverified cost assumptions;
- Celery tasks, periodic synchronization or scheduled API polling;
- a separate frontend build system or SPA;
- a global shared API token;
- using monitoring-agent API keys as Vast.ai credentials;
- accepting an arbitrary API URL from the browser.

If write operations are added later, implement dedicated allow-listed service methods and authenticated POST views with CSRF protection and explicit user confirmation. Never expose a generic “proxy this URL/method/body” endpoint.

---

## 4. Recommended project structure

Create a new Django app named `vast_ai` at the same level as `accounts`, `dashboard`, and `metrics_app`:

```text
gpu_monitor/
├── gpu_monitor/
│   ├── settings.py
│   └── urls.py
├── accounts/
│   ├── models.py
│   ├── views.py
│   ├── urls.py
│   └── templates/accounts/
│       └── profile.html
├── dashboard/
│   ├── views.py
│   ├── urls.py
│   └── templates/...
├── metrics_app/
├── rigs/
└── vast_ai/
    ├── __init__.py
    ├── apps.py
    ├── admin.py
    ├── models.py
    ├── urls.py
    ├── views.py
    ├── services/
    │   ├── __init__.py
    │   ├── api.py
    │   ├── security.py
    │   └── reporting.py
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

The names can be adapted to project conventions, but maintain the separation of concerns:

- `models.py`: encrypted credential and connection metadata only;
- `services/security.py`: encrypt/decrypt token;
- `services/api.py`: HTTP client and endpoint methods;
- `services/reporting.py`: normalize external response data for templates;
- `views.py`: authentication, credential lookup, query validation, orchestration, rendering;
- templates: presentation only.

---

## 5. Django registration and routing

### 5.1 `vast_ai/apps.py`

```python
from django.apps import AppConfig


class VastAiConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "vast_ai"
    verbose_name = "Vast.ai Monitoring"
```

### 5.2 `INSTALLED_APPS`

Add the app to `gpu_monitor/settings.py`:

```python
INSTALLED_APPS = [
    # Existing apps...
    "accounts",
    "dashboard",
    "metrics_app",
    # New external integration:
    "vast_ai.apps.VastAiConfig",
]
```

Use the existing project style if apps are listed differently. Do not add a second authentication app or custom user model.

### 5.3 `vast_ai/urls.py`

```python
from django.urls import path
from . import views

app_name = "vast_ai"

urlpatterns = [
    path("", views.report, name="report"),
]
```

### 5.4 Root `gpu_monitor/urls.py`

Add one include and preserve all current routes:

```python
from django.contrib import admin
from django.urls import path, include

urlpatterns = [
    path("admin/", admin.site.urls),
    path("", include("accounts.urls")),
    path("", include("metrics_app.urls")),
    path("", include("dashboard.urls")),
    path("dashboard/vast-ai/", include("vast_ai.urls")),
]
```

The dashboard app's own `urls.py` should not need a Vast.ai route. The separate app owns its route namespace.

---

## 6. Credential architecture and security

### 6.1 Do not confuse the two API credentials

The project already has a monitoring-agent API-key system. It authenticates agents that submit metrics to this Django server. Its existing flow uses:

- `accounts.ApiKey`;
- HMAC-SHA256 lookup identifiers via `API_KEY_LOOKUP_SECRET`;
- Argon2 hashes for final verification;
- active/revoked key state and key transfer logic.

That system is unrelated to Vast.ai authentication. Do not change it.

Use these names consistently:

| Name | Purpose | Storage/use |
|---|---|---|
| Monitoring-agent API key | Authenticates a rig/agent sending metrics to this project | Existing `accounts.ApiKey`, one-way Argon2 verifier and HMAC lookup |
| `API_KEY_LOOKUP_SECRET` | Derives lookup values for the existing agent-key system | Existing environment secret; do not repurpose |
| Vast.ai API token | Authenticates this user's outgoing API requests to Vast.ai | Reversibly encrypted in `VastAIConnection` |
| `VAST_AI_ENCRYPTION_KEY` | Encrypts/decrypts stored Vast.ai API tokens | Dedicated environment secret; never store in DB or source control |

Do not name the Vast.ai token `API_KEY`, `api_key`, or `ApiKey` in application code where it can be confused with the agent credential. Prefer `vast_ai_token`, `api_token`, and `api_token_ciphertext`.

### 6.2 `.env.example`

Extend the existing `.env.example` with a separate variable:

```dotenv
# Existing monitoring-agent API-key lookup secret. DO NOT change its purpose.
API_KEY_LOOKUP_SECRET=

# Vast.ai API token encryption key (Fernet URL-safe base64 key).
# Generate with:
# python -c "import base64,secrets; print(base64.urlsafe_b64encode(secrets.token_bytes(32)).decode())"
VAST_AI_ENCRYPTION_KEY=
```

Do not use `DJANGO_SECRET_KEY` or `API_KEY_LOOKUP_SECRET` as a fallback encryption key. Do not derive the Fernet key from either of those values. A dedicated independent key provides separation and permits independent operational management.

### 6.3 Generate the encryption key

Install `cryptography` using the project's dependency-management convention. Add it to the actual requirements/lock file, not just a shell command.

Generate the key with Python's standard-library `secrets` module, then encode the 32 random bytes in the URL-safe Base64 format required by Fernet:

```bash
python -c "import base64,secrets; print(base64.urlsafe_b64encode(secrets.token_bytes(32)).decode())"
```

This produces 32 cryptographically random bytes (256 bits of entropy), encoded as a 44-character URL-safe Base64 string. That is the key format expected by `cryptography.fernet.Fernet`.

Do **not** pass the raw output of `secrets.token_hex(32)` directly to `Fernet`: `token_hex(32)` produces a 64-character hexadecimal representation, not Fernet's required URL-safe Base64 representation. The command above generates random bytes directly and encodes those bytes correctly. `Fernet.generate_key()` would also produce a valid key; using `secrets` here is an equivalent generation approach and does not change the encryption implementation.

Set the generated value in the server's environment/secret manager as `VAST_AI_ENCRYPTION_KEY`. All Django workers and instances that need to decrypt credentials must use the same key.

### 6.4 Loss or regeneration of the encryption key

Key loss is an accepted recovery condition for this project. The Vast.ai dashboard stores no historical API response data that needs to be recovered. If the encryption key is lost or regenerated, stored ciphertext cannot be decrypted; each affected user enters their Vast.ai token again in their profile.

Implementation requirements:

- do not implement key versioning or elaborate key rotation for v1;
- do not delete ciphertext automatically when decryption fails;
- show “Reconnect required” or an equivalent state;
- allow a replacement token to overwrite ciphertext **without decrypting the old ciphertext**;
- removal must also work when old ciphertext cannot be decrypted;
- never crash the entire Django site because the Vast.ai encryption setting is missing or invalid;
- do not silently generate an encryption key at runtime (multiple workers would generate different keys and credentials would become unreadable).

A missing/malformed encryption key should disable Vast.ai credential save/decrypt operations with a clear, non-secret error. It must not affect login, rig telemetry, or other apps.

### 6.5 `settings.py`

Use the project's existing environment loader. The minimal setting is:

```python
VAST_AI_ENCRYPTION_KEY = os.environ.get("VAST_AI_ENCRYPTION_KEY", "")
```

Do not make the app startup fail if this is blank. Fail closed only when an operation tries to encrypt/decrypt a token, and show a useful configuration message in the Vast.ai profile section.

### 6.6 `vast_ai/services/security.py`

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

Do not return low-level exception content to a user. It can contain implementation details. Log only a safe event name and user ID; never log ciphertext or plaintext token.

### 6.7 `vast_ai/models.py`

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

Do not add token plaintext to `__str__`, admin list columns, model `repr`, audit logs, or exception messages. Do not register a model admin form that displays ciphertext by default. If admin integration is desired, make the ciphertext read-only and masked or omit model registration entirely.

### 6.8 User-facing credential lifecycle

- **No connection record:** profile shows “Not connected”.
- **Ciphertext exists and decrypts:** profile shows “Credential stored” and `last_validated_at`; this does not prove that the token has not since been revoked by Vast.ai.
- **Ciphertext exists but `InvalidToken`:** show “Reconnect required”; do not try API calls.
- **Encryption key missing/invalid:** show a server-configuration error; user cannot store a replacement until the server configuration is fixed.
- **New token submitted:** validate with `GET /api/v0/users/current`; encrypt and save only after successful validation.
- **Invalid replacement token:** preserve the existing ciphertext unchanged.
- **Explicit remove:** delete the connection record or clear the credential, using POST + CSRF. Removal must work even when ciphertext is undecryptable.

---

## 7. Profile-page integration

The existing `accounts.views.profile_view()` processes a POST `action` value and currently supports `change_password` and `update_power_settings`. Add Vast.ai actions without changing either existing branch.

Use distinct action names:

- `update_vast_ai_token`
- `remove_vast_ai_connection`

Do not reuse `create_api_key`, `ApiKey`, or the existing monitoring-agent API-key forms.

### 7.1 Profile view integration fragment

The following is a reference fragment. Merge it into the existing view; do not replace the existing password/electricity logic.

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

**Implementation note:** import `VastAICredentialNeedsReconnect` and catch it explicitly, as in the helper below. In the remove branch, capture `connection_id = connection.pk` before deleting the row; deletion sets the in-memory model primary key to `None` on current Django versions.

### 7.2 Recommended helper for profile status

A small helper avoids repeating connection-state logic in the view:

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

### 7.3 Profile template form

Add a separate section to `accounts/profile.html`. The user's existing profile template must be inspected before insertion so the new card follows its actual form layout. Example:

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

Do not use `value="{{ decrypted_token }}"` or otherwise pre-fill the token. Do not add the token to HTML data attributes, JavaScript, query strings, hidden inputs, or browser storage.

---

## 8. Vast.ai API integration

### 8.1 API base URL and authentication

Use the official API base:

```text
https://console.vast.ai/api
```

Every request uses:

```http
Authorization: Bearer <VAST_AI_API_TOKEN>
Accept: application/json
```

All requests must be made from Django's server-side Python code. Never call Vast.ai directly from browser JavaScript because that would expose the token.

### 8.2 Required endpoints

The v1 report uses four GET endpoints:

| Purpose | Method and path | Important parameters |
|---|---|---|
| Validate token and obtain Vast.ai user ID | `GET /v0/users/current` | None |
| Earnings report | `GET /v0/users/{user_id}/machine-earnings` | `last_days` |
| Latest invoice/billing records | `GET /v1/invoices` | Required `select_filters` containing `when` range; `latest_first=true`; `limit=3` |
| Machines owned by authenticated Vast.ai user | `GET /v0/machines` | Required query `user_id` |

**Do not accept `user_id` from the browser.** Obtain it from `/v0/users/current` using the same token, validate that the response contains an ID, and pass that ID to the earnings and machine endpoints.

### 8.3 `GET /v0/users/current`

Official documentation: [show user](https://docs.vast.ai/api-reference/accounts/show-user)

Example request:

```python
response = session.get(
    "https://console.vast.ai/api/v0/users/current",
    headers={"Authorization": f"Bearer {token}"},
    timeout=(5, 20),
)
```

The current response schema documents fields including `id`, `key_id`, `email`, `balance`, `ssh_key`, and `sid`. Use the `id` for subsequent requests. Do not expose `ssh_key` or `sid` in the account panel or raw JSON output; these are sensitive account fields and are not needed for this report. Use an allow-list of display fields such as ID, email, balance and username if present.

The endpoint returns 401 for invalid credentials. Treat this as a credential/authentication error and direct the user to reconnect. Do not delete the saved token automatically; the user may have a transient permissions or account issue.

### 8.4 `GET /v0/users/{user_id}/machine-earnings`

Official documentation: [show earnings](https://docs.vast.ai/api-reference/billing/show-earnings)

Example:

```python
payload = client.get_json(
    f"v0/users/{user_id}/machine-earnings",
    params={"last_days": period_days},
)
```

Documented query parameters include:

- `last_days`: number of days to look back;
- `sday`, `eday`: explicit start/end day values;
- `machid`: optional machine ID filter.

Use `last_days` for the first version. Validate the selected period server-side (recommended options: 7, 30, 90, 365; default 30). Do not trust an arbitrary unbounded query parameter.

Response shape documented by Vast.ai:

```json
{
  "summary": {
    "total_gpu": 123,
    "total_stor": 123,
    "total_bwu": 123,
    "total_bwd": 123
  },
  "current": {
    "balance": 123,
    "service_fee": 123,
    "total": 123,
    "credit": 123
  },
  "per_machine": [
    {
      "machine_id": 123,
      "gpu_earn": 123,
      "sto_earn": 123,
      "bwu_earn": 123,
      "bwd_earn": 123
    }
  ],
  "per_day": [
    {
      "day": 123,
      "gpu_earn": 123,
      "sto_earn": 123,
      "bwu_earn": 123,
      "bwd_earn": 123
    }
  ]
}
```

The endpoint documentation shows a 429 rate-limit response whose message refers to an endpoint threshold of 2.0 seconds. Do not auto-refresh this report every few seconds. Use a manual refresh button and do not call the earnings endpoint repeatedly from multiple page fragments.

### 8.5 `GET /v1/invoices`

Official documentation: [show invoices](https://docs.vast.ai/api-reference/billing/show-invoices)

**Important:** this endpoint requires `select_filters`, and the `when` range inside it is required. A missing/invalid `when` may return HTTP 200 with `success: false`; checking only the HTTP status is insufficient.

Use a UTC Unix-time range from epoch to current time to select all available invoice/billing transactions, newest first, limited to three:

```python
import json
from datetime import datetime, timezone

now_epoch = int(datetime.now(timezone.utc).timestamp())
filters = {
    "when": {
        "gte": 0,
        "lte": now_epoch,
    }
}

payload = client.get_json(
    "v1/invoices",
    params={
        "select_filters": json.dumps(filters, separators=(",", ":")),
        "latest_first": "true",
        "limit": 3,
    },
)
```

The response contains `success`, `count`, `total`, `next_token`, and `results`. Each result can include `start`, `end`, `type`, `source`, `description`, `amount`, `metadata`, and `items`.

For exactly three latest transactions, a first page with `limit=3` and `latest_first=true` is sufficient. Do not fetch further pages unless the product requirement changes. If pagination is later needed, pass the previous response's `next_token` as `after_token` until it is null.

Do not assume `amount_cents` and `amount` have the same unit. Preserve the documented/API-returned semantics and inspect actual responses. Preserve the sign: do not convert negative transactions into positive values. Treat invoice records as billing transactions, not necessarily formal tax invoices.

### 8.6 `GET /v0/machines`

Official documentation: [show machines](https://docs.vast.ai/api-reference/machines/show-machines)

Current docs list `user_id` as a **required query parameter**:

```python
payload = client.get_json(
    "v0/machines",
    params={"user_id": user_id},
)
```

The documented response envelope is:

```json
{
  "machines": [
    {"id": "...", "name": "..."}
  ]
}
```

The formal schema is intentionally minimal. Actual account responses can contain many additional fields, as in the sample supplied earlier in this conversation. Treat machine records as dynamic dictionaries, not fixed Django models or rigid serializers. Keep meaningful known fields in named UI sections and preserve an expandable, sanitized raw payload for unknown fields.

### 8.7 `services/api.py` — reference client

The external agent may refine this code, but must preserve its contracts and safety properties.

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

Notes for the agent:

- Do not display the full `user` response. It may contain `ssh_key` and `sid`; use a safe allow-list.
- For error reporting, use the exception class to select a user-facing message. Do not return full upstream error bodies, request headers, or token-containing exception strings.
- Do not send Authorization headers to an HTTP logging middleware or APM tracer. If the project has request tracing, redact this header.
- Do not retry arbitrary methods. The first release is GET-only; the retry configuration is explicitly GET-only.
- Keep TLS verification enabled. Do not use `verify=False`.
- Ensure `response.json()` handles an empty response and invalid JSON.
- The client uses fixed paths. Do not expose a generic outbound request/proxy method to the browser.

---

## 9. Report data normalization

Keep API parsing and calculations in `services/reporting.py`; templates should not contain calculation logic beyond presentation conditions.

Use `Decimal` for money and percentage calculations. Avoid binary floating point for financial totals.

### 9.1 Defensive payload extraction

API envelopes may evolve. Accept the documented `machines` and `results` envelopes but reject unexpected types with a safe error. Do not silently turn a malformed payload into a plausible report.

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
```

Do not assume that `num_gpus` is positive or `gpu_name` is present. The sample account response includes unlisted/sparse machine records with `num_gpus=0`, null GPU fields and valid machine IDs. Include those machines in the report; label them as “No GPU details” or similar rather than rendering `0× None`.

### 9.2 Machine earnings sources must remain separate

Two different sources are available and must not be combined or mislabeled:

**A. Fields on the machine record:**

- `earn_hour`
- `earn_day`

Display these as machine API-reported values, for example:

```text
Avg. earnings (machine API): $0.42/hr · $11.15/day
```

Use the values as returned. Do not calculate `earn_day` from `earn_hour` or vice versa.

**B. Historical earnings endpoint:**

Each `per_machine` earnings record can contain:

- `machine_id`
- `gpu_earn`
- `sto_earn`
- `bwu_earn`
- `bwd_earn`

For each machine, calculate the requested-period total from the available components, then:

```python
historical_total = (
    gpu_earn + storage_earn + bandwidth_in_earn + bandwidth_out_earn
)
historical_daily_average = historical_total / Decimal(period_days)
```

Display separately, e.g.:

```text
$13.27/day — historical average over the last 30 days
```

The value in the example is illustrative. Use actual response data. This average divides the returned selected-period totals by the requested lookback length; it is not a forecast and not equivalent to the machine's `earn_day` field.

Reference implementation for building the per-machine historical index:

```python
from decimal import Decimal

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
```

Note: confirm whether duplicate `machine_id` records are legitimate components or duplicate API rows. The implementation above aggregates them; if the API guarantees uniqueness, assert/record a duplicate rather than silently overwriting.

Requirements:

- join earnings to machines by string-normalized `machine_id` and machine `id`;
- handle int/string ID representations;
- do not assume the earnings response has a record for every machine;
- if there is no per-machine earnings record, display “No historical earnings data” rather than inventing `$0.00`;
- if all component fields are absent/null, mark the result unavailable rather than treating unknown data as zero;
- preserve negative components if the API returns adjustments;
- if one component is missing but other components are present, sum only known components and make the partial-data condition explicit if needed;
- do not double-count summary totals and `per_machine` totals.

### 9.3 Global earnings

The documented `summary` has `total_gpu`, `total_stor`, `total_bwu`, and `total_bwd`. Show these as component totals for the selected report period.

The `current` object contains `balance`, `service_fee`, `total`, and `credit`. These are current account fields, not earnings-period totals. Do not label `current.balance` as earnings.

The `per_day` list contains daily components. Compute a daily chart value by summing the available component values for each day. Sort chronologically by parsed day/timestamp before chart output. Do not use raw API text as executable JavaScript; pass chart data through Django's `json_script` filter.

### 9.4 Invoice normalization

Display the newest three records returned by the invoices endpoint. Use API sorting (`latest_first=true`) as primary ordering. Preserve amount sign and source/type/description. Convert timestamps from Unix seconds in UTC and let Django/local timezone formatting handle display. Preserve metadata/items in an escaped expandable section; never use `|safe` for API-provided content.

### 9.5 Machine field mapping

The sample machine response provided by the project owner contains the following useful fields. Group them into the interface. Keep unknown fields accessible in a safe expandable “Additional API fields” section.

| UI group | Machine API fields | Notes |
|---|---|---|
| Identity | `id`, `machine_id`, `hostname`, `geolocation`, `public_ipaddr` | Display ID even if hostname is missing. |
| GPU | `num_gpus`, `gpu_name`, `gpu_ram`, `total_flops`, `gpu_max_cur_temp`, `gpu_lanes`, `gpu_mem_bw`, `bw_nvlink`, `pci_gen`, `pcie_bw`, `cuda_max_good`, `gpu_occupancy` | Do not render absent values as `None`. |
| Host | `cpu_name`, `cpu_ram`, `cpu_cores`, `cpu_arch`, `mobo_name` | `cpu_cores` semantics can be logical threads in the sample; label neutrally as “CPU cores/threads (API)” until verified. |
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

Unit conversions must be explicitly tested against the supplied sample and the API's actual semantics. Earlier sample values suggest `gpu_ram` and `cpu_ram` are reported in MB and can be displayed as decimal GB (`MB / 1000`), but verify against the exact Vast.ai schema/real payload before locking the label. Do not silently treat MB as MiB or GB as GiB.

### 9.6 Raw JSON sanitization

The account response can contain `ssh_key` and `sid`; never dump the complete account response into the HTML. Use an allow-list for account display.

If raw machine payloads are displayed, recursively redact sensitive keys such as:

```python
SENSITIVE_KEY_FRAGMENTS = {
    "token", "api_key", "authorization", "password", "secret",
    "ssh_key", "sid", "cookie", "credential", "private_key",
}
```

Consider omitting/summarizing `clients` rather than exposing the entire nested structure. Use Django template autoescaping and never render API text with `|safe`.

---

## 10. Earnings, invoices and machine presentation

### 10.1 Page-level structure

The report should extend the existing base template and use the platform's dark visual language. Recommended tabs/sections:

1. **Overview** — account identity, current balance, period earnings, machine counts, latest transactions.
2. **Machines** — searchable, filterable detailed machine cards.
3. **Earnings** — component breakdown, per-day chart, per-machine table.
4. **Invoices** — three latest billing transactions.
5. **Account** — allow-listed account fields and connection status. Avoid raw secret fields.

A single page with local tab switching is sufficient. No React/Vue or separate build system is needed.

### 10.2 Machine-card hierarchy

The machine card should prioritize operationally meaningful information:

**Header:** GPU count/model, machine ID, hostname, location, public IP, verification/listing badges.

**Quick metrics:** GPU temperature, reliability, running rentals, occupancy, and machine API earnings.

**Primary specification panels:**

- GPU hardware;
- Host system;
- Network;
- Storage.

**Financial row:**

- machine API: `earn_hour` and `earn_day`;
- historical earnings average from the selected period, clearly labeled separately.

**Expandable secondary panels:** listing/pricing, rental detail, reliability/diagnostics, lifecycle, software/VM settings, machine notices, sanitized additional API fields.

Do not put every API field at the same visual priority. Omit only null/empty values from concise specification panels, while preserving meaningful `0` and `False`. Empty-list handling should be deliberate.

### 10.3 Storage bar caution

Do not create a “disk used” progress bar from `alloc_disk_space` unless the API's meaning is confirmed. `disk_space`, `max_disk_space`, `alloc_disk_space`, and `avail_disk_space` may represent different concepts and may not sum to a consistent total. If the application does create an allocation/capacity bar, label exactly which two source values it compares (for example “Allocated / Max capacity”), and clamp the display percentage to 0–100 without modifying the underlying values.

### 10.4 Responsive search/filter/sort

Machine UI should support:

- free-text search across ID, hostname, GPU model, CPU model, IP, and location;
- listed/unlisted filter;
- verified/unverified/unknown filter;
- sorting by GPU name, machine ID, daily machine API earnings, historical daily average, reliability, and temperature;
- empty results message;
- clear-filters button.

Implement client-side filtering over the already rendered machine records. Do not send a Vast.ai API request for every keystroke. Avoid adding custom CSS classes; use Tailwind utility classes. If the existing platform has reusable JS helpers, use them rather than introducing a new global namespace.

### 10.5 Template base

The report should start with:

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

Use the actual block names from the deployed `base.html`. `Chart.js`, HTMX and Tailwind are already loaded by the owner's base template and should not be loaded again.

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

---

## 11. Vast.ai report view

### 11.1 `vast_ai/views.py`

Reference orchestration. Use the existing project's preferred decorators and error conventions where appropriate.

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

Agent must adapt imports to the actual exception classes and naming used in `services/api.py`. Do not catch broad `Exception` and hide programming defects. Log stack traces for unexpected application exceptions using a logger with token/header redaction.

### 11.2 Do not use a staff-only restriction

The prior prototype used one global token and therefore considered staff-only access. That design is superseded. The new design uses one credential per authenticated user. Any logged-in user can access their own Vast.ai report. The query must always use the authenticated `request.user` to select the connection record.

Never allow a request parameter such as `?user_id=...` to select another platform user's credential or Vast.ai account.

### 11.3 Cache policy

Version 1 should not persist Vast.ai API response data in application database tables. Do not add a database-backed snapshot/history model.

The Vast.ai earnings endpoint documents a rate limit. At minimum:

- no automatic frequent polling;
- one API report fetch on page load/manual refresh;
- no API call per search/filter/sort interaction;
- no call to the API while merely rendering the profile page;
- if short-lived response caching is added, use an explicitly non-database cache backend (e.g. Redis/Memcached) and a per-user cache key; do not assume the existing Django cache backend is non-database until inspected.

A short TTL (e.g. 15–30 seconds) may be added after the external agent checks the deployed `CACHES` configuration. If the current cache backend is database-backed, do not store report payloads there because the stated v1 requirement is not to persist collected Vast.ai data in the DB.

Do not cache decrypted tokens in shared/global module variables. Fetch and decrypt per request, or use a short-lived request-local variable only.

---

## 12. Error-state design

The UI should distinguish these states rather than display a blank page:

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

## 13. Testing plan

Tests must use mocked HTTP responses. Automated tests must not require a live Vast.ai API token or send real account data.

### 13.1 Security tests

- encrypt/decrypt round trip;
- blank token rejected;
- missing `VAST_AI_ENCRYPTION_KEY` raises a controlled configuration exception;
- malformed Fernet key raises a controlled configuration exception;
- altered ciphertext raises `VastAICredentialNeedsReconnect`;
- a credential can be overwritten without decrypting previous ciphertext;
- changing encryption key makes existing ciphertext require reconnect;
- token/plaintext/ciphertext never appears in `repr`, logs, audit event payloads, or rendered HTML.

### 13.2 API tests

Mock and assert:

- `GET /api/v0/users/current` uses `Authorization: Bearer ...`;
- earnings path contains the user ID from `users/current` and query contains `last_days`;
- invoices query contains JSON `select_filters` with `when.gte` and `when.lte`, `latest_first=true`, and `limit=3`;
- machines query contains required `user_id`;
- invoice response `{success:false}` is treated as an API failure even with HTTP 200;
- 401/403, 429, 5xx, timeout, invalid JSON and unexpected envelope are mapped correctly;
- session is closed;
- request paths are fixed and cannot be selected by the user.

### 13.3 Profile tests

- user A's Vast.ai connection cannot be fetched by user B;
- valid token is validated before saving;
- invalid replacement does not overwrite existing ciphertext;
- encryption configuration error does not store plaintext;
- remove action deletes the user's connection only;
- removal works even if ciphertext cannot be decrypted;
- existing password and electricity-setting actions still work;
- CSRF middleware is respected in integration tests;
- no Vast.ai token appears in audit event details.

### 13.4 Report tests

Use the supplied example machine payload (including sparse machine 158488 and populated RTX 4090/RTX 5090 entries) as a fixture. Test:

- sparse unlisted machine displayed without `0× None`;
- `listed=False` preserved;
- `num_gpus=0` preserved;
- numeric zero and boolean false are shown where meaningful;
- null/empty fields do not produce noisy placeholder rows;
- `earn_hour=0.4172457` displays approximately `$0.42/hr`;
- `earn_day=11.145539` displays approximately `$11.15/day`;
- historical per-machine total divided by selected period appears separately;
- historical average is not derived from `earn_hour`/`earn_day`;
- different numeric/string ID representations join correctly;
- missing per-machine earnings is not rendered as an invented zero;
- negative invoice amount retains its sign;
- invoice ordering is newest first;
- sensitive user fields (`ssh_key`, `sid`) are not rendered;
- unknown machine fields are safely escaped/redacted in expandable data;
- chart data uses `json_script` and handles empty daily records.

### 13.5 Django integration tests

- `python manage.py check` passes;
- `python manage.py makemigrations --check --dry-run` passes after creating migration;
- `python manage.py migrate` applies the new `vast_ai` migration;
- authenticated user without connection sees the connect state/redirect;
- authenticated user with own connection gets report;
- unauthenticated user is redirected to login by `login_required`;
- no changes/regressions to existing `dashboard` and `accounts` routes;
- existing test suite remains green.

---

## 14. Edge cases the implementation agent must explicitly handle

### Credentials and encryption

1. User has no Vast.ai connection.
2. User submits an empty token.
3. User submits a whitespace-only token.
4. User submits an excessively long token; enforce a conservative maximum input size (e.g. 4 KiB) without assuming a fixed token length.
5. User submits a malformed/revoked/expired token.
6. Vast.ai validation times out.
7. Valid token is submitted but encryption key is not configured.
8. `VAST_AI_ENCRYPTION_KEY` is malformed.
9. Key is regenerated after credentials were stored.
10. Existing ciphertext is corrupted/truncated.
11. User replaces token after encryption key rotation; replacement must not decrypt old value.
12. User removes connection after key rotation; removal must still work.
13. Two different users connect different Vast.ai accounts; no cross-user leakage.
14. Multiple web workers must share the same encryption key.
15. Password change/session refresh must not affect Vast.ai connection.
16. Monitoring-agent API key forms/actions must remain completely independent.


### API behavior

16. `users/current` returns an ID as integer or numeric string.
17. `users/current` returns HTTP 200 but missing ID.
18. Vast.ai returns 401 or 403.
19. Vast.ai returns 429 with/without `Retry-After`.
20. Vast.ai returns 5xx.
21. DNS, TLS, socket or read timeout.
22. Invalid JSON, empty body, HTML error page.
23. API-level `success:false` with HTTP 200.
24. Earnings endpoint returns empty `per_machine` or `per_day`.
25. Invoice endpoint rejects missing/invalid `select_filters` despite HTTP 200.
26. Invoice endpoint returns fewer than three records.
27. Invoice `next_token` is present; do not paginate in v1 unless explicitly needed.
28. Machines response returns an empty list.
29. Machines response contains one sparse/no-GPU machine.
30. Machines response has unexpected envelope or malformed record.
31. API adds or removes fields without notice.
32. A single endpoint fails while other endpoints succeed; do not mislabel missing data as zero.

### Numeric and semantic data

33. `earn_hour` or `earn_day` is `0`, `null`, negative, or a numeric string.
34. Historical earnings record absent for a machine.
35. Some per-machine earnings components are null/missing.
36. Negative earnings adjustments/refunds.
37. Summary totals and per-machine totals do not reconcile exactly; show source totals separately and do not silently adjust.
38. A machine ID is int in one response and string in another.
39. Duplicate machine IDs or duplicate per-machine earning records; define and test aggregation behavior rather than overwriting silently.
40. Reliability fraction `0.995` vs already-percent value `99.5`; do not multiply all numbers indiscriminately.
41. Temperature `0` should not be omitted due to truthiness checks.
42. `listed=False` must not be treated as missing.
43. `num_gpus=0` must not be mistaken for absent data.
44. Memory units MB/MiB and GB/GiB must be labeled consistently.
45. CPU cores vs logical threads is ambiguous in the supplied sample; label neutrally until verified.
46. Disk fields may not add up; do not show a false “used” value.
47. Unix timestamps, ISO timestamps, null dates, invalid dates and timezone/DST conversion.
48. Large decimals/float precision; use `Decimal` for money.
49. Empty/malformed dictionaries and nested lists.
50. Long `bid_image_args` strings and machine notices; keep expandable and escaped.

### UI and web safety

51. No custom CSS classes for the new page; Tailwind utilities only (shared base styles are allowed).
52. Do not duplicate Tailwind/HTMX/Chart.js scripts already loaded by `base.html`.
53. Never use `|safe` on API values.
54. Use `json_script` for chart payloads.
55. Do not show account `ssh_key`, `sid`, auth headers or token fields.
56. Do not expose client/renter personal details unnecessarily.
57. Do not put credentials in URL/query strings, HTML, data attributes, JavaScript or local storage.
58. Machine search/filter/sort must be client-side and must not trigger API calls.
59. Do not automatically poll the earnings endpoint; documented 429 behavior makes frequent refresh unsafe.
60. Mobile layout must preserve readable card groups and horizontal-scroll navigation if tabs overflow.

---

## 15. Operational setup and deployment steps

The external agent should execute these from the directory containing `manage.py`.

### 15.1 Create the app

```bash
python manage.py startapp vast_ai
```

Create `services/`, `templates/vast_ai/partials/`, and `tests/` packages/directories and their `__init__.py` files as appropriate.

### 15.2 Dependency

Add `cryptography` to the project's managed dependency file. `requests` may already be installed; verify before adding duplicate dependencies. Use current project version constraints.

### 15.3 Register app and settings

- add `vast_ai.apps.VastAiConfig` to `INSTALLED_APPS`;
- add `VAST_AI_ENCRYPTION_KEY` loading to settings;
- add the key to `.env.example` with generation instructions;
- configure it in the actual deployment environment/secret store.

### 15.4 Add route and navigation

- include `vast_ai.urls` at `dashboard/vast-ai/` in root project URL configuration;
- add a desktop navigation link in `base.html`;
- add the same link to mobile navigation;
- use `{% url 'vast_ai:report' %}`.

### 15.5 Create and apply migration

```bash
python manage.py makemigrations vast_ai
python manage.py migrate
```

The migration should create only `VastAIConnection` (unless existing project conventions require ancillary metadata). It must not alter the `User` model or `accounts.ApiKey` table.

### 15.6 Checks

```bash
python manage.py check
python manage.py test vast_ai
python manage.py test accounts
python manage.py test dashboard
```

Run the full existing test suite too, using the project's normal test command.

### 15.7 Manual smoke test

1. Sign in as a normal user.
2. Open profile and verify the Vast.ai section says not connected.
3. Submit an invalid token and verify no connection is saved.
4. Submit a valid Vast.ai token and verify current-user validation succeeds.
5. Confirm the DB stores ciphertext, not plaintext.
6. Open `/dashboard/vast-ai/` and confirm only that user's data appears.
7. Confirm earnings and machine earnings display separately.
8. Confirm all machines, including unlisted/sparse entries, are present.
9. Confirm latest three invoice transactions are returned.
10. Change `VAST_AI_ENCRYPTION_KEY` in a development-only environment and verify reconnect-required state.
11. Re-enter a new token and verify it overwrites the old ciphertext without requiring the old key.
12. Remove the connection and verify report access requests reconnection.
13. Verify a second user cannot see the first user's account, even by changing URL parameters.
14. Confirm the monitoring agent can still authenticate and ingest telemetry using existing `ApiKey` keys.

---

## 16. Acceptance criteria

The work is complete only when all of the following are true:

- [ ] `vast_ai` is a separate registered Django app.
- [ ] The root URL include exposes `/dashboard/vast-ai/` under `vast_ai:report`.
- [ ] Existing accounts/dashboard/metrics routes remain unchanged and resolve correctly.
- [ ] `VastAIConnection` is one-to-one with `AUTH_USER_MODEL`.
- [ ] No changes are made to `accounts.ApiKey`, `API_KEY_LOOKUP_SECRET` behavior, or agent API authentication.
- [ ] Vast.ai token is validated via `/v0/users/current` before being saved.
- [ ] Vast.ai token is encrypted using a dedicated `VAST_AI_ENCRYPTION_KEY` and Fernet.
- [ ] Plaintext token is never stored, rendered, logged or audited.
- [ ] Replacing token preserves old value on validation failure.
- [ ] Replacing/removing token works after encryption-key regeneration without decrypting old ciphertext.
- [ ] Missing/invalid encryption key does not break unrelated Django apps.
- [ ] Per-user connection lookup prevents cross-account data access.
- [ ] Earnings call uses the user ID from `users/current` and `last_days`.
- [ ] Invoice call uses required `select_filters.when`, `latest_first=true`, `limit=3`.
- [ ] Machine call uses required `user_id` query parameter.
- [ ] The report does not write Vast.ai API payloads to database models.
- [ ] Machine cards show all meaningful supplied fields, including `earn_hour` and `earn_day`.
- [ ] Historical per-machine daily average is calculated separately from machine `earn_day`.
- [ ] Zero and False values are preserved; null/empty fields are handled cleanly.
- [ ] Account `ssh_key` and `sid` are not shown.
- [ ] API data is autoescaped; chart data uses `json_script`.
- [ ] Template extends the shared `base.html`; Tailwind is used without duplicate CDN imports or custom component CSS.
- [ ] API errors, rate limits, empty states and reconnect states are handled.
- [ ] Automated tests pass with mocked API responses.
- [ ] Manual smoke test confirms no regression to rig ingestion or monitoring-agent authentication.

---

## 17. Source files and repository areas to inspect before implementation

The agent has access to the live development project and must inspect the current checked-out branch. The following files were supplied by the project owner and informed this design:

- `gpu_monitor/gpu_monitor/urls.py` — root URL configuration;
- `gpu_monitor/accounts/views.py` — `profile_view()` action handling;
- `gpu_monitor/accounts/urls.py` — existing profile route `accounts:profile`;
- `gpu_monitor/accounts/models.py` — custom `User` and existing `ApiKey` implementation;
- `gpu_monitor/dashboard/views.py` — existing rig views, imports, caching and permission patterns;
- `gpu_monitor/dashboard/urls.py` — existing `dashboard` namespace and rig routes;
- `gpu_monitor/templates/base.html` or the actual location of `base.html` — Tailwind, HTMX, Chart.js and block names;
- `gpu_monitor/accounts/templates/accounts/profile.html` — actual profile layout and form structure;
- `.env.example`, `settings.py`, requirements/lock file and deployment environment configuration.

The external agent must not assume these files are byte-for-byte identical to the supplied excerpts. Verify the current version before making changes and merge additions rather than overwriting existing code.

---

## 18. Official Vast.ai API references

The following official documentation pages were checked for this handoff. Re-check them during implementation in case Vast.ai changes its API contract.

1. [show user — `GET /api/v0/users/current`](https://docs.vast.ai/api-reference/accounts/show-user)
   - Bearer authorization;
   - returns current authenticated user information and user ID;
   - documented fields include ID, email, balance, SSH key and SID.

2. [show earnings — `GET /api/v0/users/{user_id}/machine-earnings`](https://docs.vast.ai/api-reference/billing/show-earnings)
   - Bearer authorization;
   - user ID path parameter;
   - `last_days`, `sday`, `eday`, and optional `machid` query parameters;
   - response contains summary, current values, `per_machine`, and `per_day`;
   - documents a 429 rate-limit response.

3. [show invoices — `GET /api/v1/invoices`](https://docs.vast.ai/api-reference/billing/show-invoices)
   - Bearer authorization;
   - required `select_filters` with a required `when` Unix-time range;
   - `latest_first`, `order_by`, `limit`, and `after_token` pagination options;
   - response contains `results` and `next_token`;
   - missing/invalid `when` can yield HTTP 200 with `success:false`.

4. [show machines — `GET /api/v0/machines`](https://docs.vast.ai/api-reference/machines/show-machines)
   - Bearer authorization;
   - required `user_id` query parameter;
   - response envelope contains `machines`.

---

## 19. Final implementation guidance

Treat this as a modular, per-user, read-only integration inside the existing Django deployment.

Do not complicate v1 with local machine/earnings/invoice models or a background synchronization system. Keep the token encrypted, make the external requests server-side, normalize the dynamic responses, and render them using the existing dashboard design system.

The most important correctness boundaries are:

1. **Credential separation:** Vast.ai API token is not the monitoring-agent API key.
2. **User isolation:** all credentials and reports are scoped to `request.user`.
3. **Encryption:** Fernet key is dedicated and external to the database; credential replacement works after key loss.
4. **API correctness:** `user_id`, `last_days`, and required invoice `select_filters.when` are passed exactly as documented.
5. **Financial correctness:** machine `earn_hour`/`earn_day` are not conflated with historical earnings averages.
6. **No response persistence:** API report data is displayed, not saved in application DB models.
7. **Django compatibility:** reuse the existing auth, URL routing, base template, Tailwind, HTMX and Chart.js without disturbing rig monitoring.

Implement in small commits, run the focused tests after each layer, and provide a final summary listing changed files, migration, test results, and any API behavior that could only be verified with a live Vast.ai account.
