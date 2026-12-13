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
    """Vast.ai rejected the supplied token (401)."""
    

class VastAIAccessDeniedError(VastAIAPIError):
    """The token is authenticated but lacks permission for this operation (403)."""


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

        if response.status_code == 401:
            raise VastAIAuthenticationError(
                "Vast.ai rejected the supplied token."
            )
        if response.status_code == 403:
            raise VastAIAccessDeniedError(
                "Vast.ai denied access. Check the token's read permissions."
            )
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
        if isinstance(limit, bool) or not isinstance(limit, int) or limit < 1:
            raise ValueError("limit must be a positive integer.")

        now_epoch = int(datetime.now(timezone.utc).timestamp())
        filters = {"when": {"gte": 0, "lte": now_epoch}}

        payload = self.get_json(
            "v1/invoices",
            params={
                "select_filters": json.dumps(filters, separators=(",", ":")),
                "latest_first": "true",
                "limit": limit,
            },
        )

        if not isinstance(payload, dict):
            raise VastAIResponseError("Unexpected invoices response format.")

        results = payload.get("results")

        if not isinstance(results, list):
            raise VastAIResponseError(
                "Invoices response did not contain a results list."
            )

        if not all(isinstance(item, dict) for item in results):
            raise VastAIResponseError(
                "Invoices response contained an invalid transaction."
            )

        return payload

    def get_machines(self, user_id: int | str) -> list[dict]:
        try:
            normalized_user_id = int(user_id)
        except (TypeError, ValueError):
            raise ValueError("user_id must be a valid integer.") from None

        if normalized_user_id <= 0:
            raise ValueError("user_id must be positive.")

        payload = self.get_json(
            "v0/machines",
            params={"user_id": normalized_user_id},
        )

        if not isinstance(payload, dict):
            raise VastAIResponseError("Unexpected machines response format.")

        if "machines" not in payload or not isinstance(payload["machines"], list):
            raise VastAIResponseError(
                "Machines response did not contain a machines list."
            )

        machines = payload["machines"]

        if not all(isinstance(item, dict) for item in machines):
            raise VastAIResponseError(
                "Machines response contained an invalid machine record."
            )

        return machines


def validate_vast_ai_token(token: str) -> dict:
    """
    Validate the token against every read endpoint required by the dashboard.

    No API response is persisted.
    """
    with VastAIClient(token) as client:
        user = client.get_current_user()
        user_id = user["id"]

        # Confirm access to the three other dashboard resources.
        client.get_earnings(user_id, last_days=1)
        client.get_latest_invoices(limit=1)
        client.get_machines(user_id)

    # Return only fields needed by the profile.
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
