from django.contrib.auth.decorators import login_required
from django.utils.translation import gettext_lazy as _
from django.shortcuts import render, redirect
from django.contrib import messages
from django.views.decorators.http import require_GET
from django.views.decorators.cache import never_cache

from .models import VastAIConnection
from .services.security import (
    VastAIEncryptionNotConfigured,
    VastAICredentialNeedsReconnect,
)
from .services.api import (
    VastAIAuthenticationError,
    VastAIAccessDeniedError,
    VastAIRateLimitError,
    VastAIUnavailableError,
    VastAIAPIError,
    fetch_account_payloads,
)
from .services.reporting import build_report_context


PERIOD_OPTIONS = [1, 7, 30, 90, 365]
ALLOWED_PERIODS = set(PERIOD_OPTIONS)


@never_cache
@login_required
@require_GET
def report(request):
    connection = VastAIConnection.objects.filter(user=request.user).first()

    if not connection or not connection.has_stored_token:
        messages.info(
            request,
            _("Connect your Vast.ai account in your profile to view this dashboard."),
        )
        return redirect("accounts:profile")

    try:
        token = connection.get_api_token()
    except VastAIEncryptionNotConfigured:
        return render(request, "vast_ai/report.html", {
            "report_state": "encryption_unavailable",
            "report_error": _("Vast.ai credential encryption is not configured on the server."),
            "period_options": PERIOD_OPTIONS,
        }, status=503)
    except VastAICredentialNeedsReconnect:
        return render(request, "vast_ai/report.html", {
            "report_state": "reconnect_required",
            "report_error": _("Your saved Vast.ai credential needs to be entered again in your profile."),
            "period_options": PERIOD_OPTIONS,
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
            "period_options": PERIOD_OPTIONS,
        })
        return render(request, "vast_ai/report.html", context)

    except VastAIAuthenticationError:
        return render(request, "vast_ai/report.html", {
            "report_state": "invalid_credentials",
            "report_error": _("Vast.ai rejected the saved token. Re-enter it in your profile."),
            "period_options": PERIOD_OPTIONS,
        }, status=401)
    except VastAIAccessDeniedError:
        return render(request, "vast_ai/report.html", {
            "report_state": "insufficient_permissions",
            "report_error": (
                _("Your Vast.ai token does not have permission to read all "
                  "required account data. Check Users, Machines and "
                  "Billing/Earnings permissions.")
            ),
            "period_options": PERIOD_OPTIONS,
        }, status=403)
    except VastAIRateLimitError:
        return render(request, "vast_ai/report.html", {
            "report_state": "rate_limited",
            "report_error": _("Vast.ai is rate limiting requests. Wait briefly before refreshing."),
            "period_options": PERIOD_OPTIONS,
        }, status=429)
    except VastAIUnavailableError:
        return render(request, "vast_ai/report.html", {
            "report_state": "upstream_unavailable",
            "report_error": _("Vast.ai is temporarily unavailable. Try again later."),
            "period_options": PERIOD_OPTIONS,
        }, status=502)
    except VastAIAPIError:
        return render(request, "vast_ai/report.html", {
            "report_state": "api_error",
            "report_error": _("Vast.ai returned an unexpected response. Try again later."),
            "period_options": PERIOD_OPTIONS,
        }, status=502)
