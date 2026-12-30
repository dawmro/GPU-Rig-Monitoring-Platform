import logging

from django.contrib.auth.decorators import login_required
from django.utils.translation import gettext_lazy as _
from django.shortcuts import get_object_or_404, render, redirect
from django.contrib import messages
from django.core.cache import cache
from django.views.decorators.http import require_GET
from django.views.decorators.cache import never_cache

from audit.middleware import log_audit_event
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


logger = logging.getLogger(__name__)

PERIOD_OPTIONS = [1, 7, 30, 90, 365]
ALLOWED_PERIODS = set(PERIOD_OPTIONS)

# One audit row per admin+target per this many seconds.
ADMIN_VIEW_AUDIT_TTL_SECONDS = 15 * 60


def _connected_connections():
    """Vast.ai connections that hold a stored token, for the admin selector."""
    return (
        VastAIConnection.objects.filter(user__is_active=True)
        .exclude(api_token_ciphertext="")
        .select_related("user")
        .order_by("user__email")
    )


def _resolve_connection(request):
    """Return ``(connection, own_connection, is_admin_view)``.

    The selection is stateless: it is read from the ``user_id`` query
    parameter on every request and honoured only for staff users. Non-staff
    users always get their own connection.
    """
    own = VastAIConnection.objects.filter(user=request.user).first()

    if not request.user.is_staff:
        return own, own, False

    raw_user_id = (request.GET.get("user_id") or "").strip()
    try:
        target_id = int(raw_user_id)
    except (TypeError, ValueError):
        return own, own, False

    if target_id == request.user.pk:
        return own, own, False

    target = get_object_or_404(_connected_connections(), user_id=target_id)
    return target, own, True


def _audit_admin_view(request, connection):
    """Record that a staff user opened another user's Vast.ai dashboard.

    Throttled with ``cache.add`` to one row per admin+target per
    ``ADMIN_VIEW_AUDIT_TTL_SECONDS`` so refreshes and period switches do not
    flood the audit log. A cache failure must never break the page.
    """
    try:
        throttled = not cache.add(
            f"vastai_admin_view:{request.user.pk}:{connection.user_id}",
            1,
            ADMIN_VIEW_AUDIT_TTL_SECONDS,
        )
    except Exception:
        logger.warning(
            "Vast.ai admin-view audit throttle unavailable; logging event unthrottled",
            exc_info=True,
        )
        throttled = False

    if throttled:
        return

    log_audit_event(
        request,
        "vastai.admin_view",
        "VastAIConnection",
        connection.pk,
        {
            "viewed_user_id": connection.user_id,
            "viewed_user_email": connection.user.email,
        },
    )


def _admin_selector_context(request, own_connection, connection, is_admin_view):
    """Context for the staff user selector; empty for non-staff users.

    The staff user's own account is the first option (``user_id=""``) and is
    represented by the "My account" entry instead of a user row, so it is
    excluded from the listed connections.
    """
    if not request.user.is_staff:
        return {}

    viewed_user = connection.user if connection else None
    return {
        "admin_user_options": list(
            _connected_connections().exclude(user_id=request.user.pk)
        ),
        "admin_own_connected": bool(own_connection and own_connection.has_stored_token),
        "viewed_user": viewed_user,
        "viewed_user_id": viewed_user.pk if is_admin_view and viewed_user else None,
        "is_admin_view": is_admin_view,
    }


def _render_report(request, context, selector_context, status=200):
    context.setdefault("period_options", PERIOD_OPTIONS)
    context.setdefault("is_admin_view", False)
    context.update(selector_context)
    return render(request, "vast_ai/report.html", context, status=status)


@never_cache
@login_required
@require_GET
def report(request):
    connection, own_connection, is_admin_view = _resolve_connection(request)
    selector_context = _admin_selector_context(
        request, own_connection, connection, is_admin_view
    )
    if is_admin_view:
        _audit_admin_view(request, connection)

    if not connection or not connection.has_stored_token:
        if request.user.is_staff:
            return _render_report(request, {
                "report_state": "no_connection",
                "report_error": _(
                    "Select a user with a connected Vast.ai API key to view their dashboard."
                ),
            }, selector_context)
        messages.info(
            request,
            _("Connect your Vast.ai account in your profile to view this dashboard."),
        )
        return redirect("accounts:profile")

    try:
        token = connection.get_api_token()
    except VastAIEncryptionNotConfigured:
        return _render_report(request, {
            "report_state": "encryption_unavailable",
            "report_error": _("Vast.ai credential encryption is not configured on the server."),
        }, selector_context, status=503)
    except VastAICredentialNeedsReconnect:
        return _render_report(request, {
            "report_state": "reconnect_required",
            "report_error": _("Your saved Vast.ai credential needs to be entered again in your profile."),
        }, selector_context, status=409)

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
        return _render_report(request, context, selector_context)

    except VastAIAuthenticationError:
        return _render_report(request, {
            "report_state": "invalid_credentials",
            "report_error": _("Vast.ai rejected the saved token. Re-enter it in your profile."),
        }, selector_context, status=401)
    except VastAIAccessDeniedError:
        return _render_report(request, {
            "report_state": "insufficient_permissions",
            "report_error": (
                _("Your Vast.ai token does not have permission to read all "
                  "required account data. Check Users, Machines and "
                  "Billing/Earnings permissions.")
            ),
        }, selector_context, status=403)
    except VastAIRateLimitError:
        return _render_report(request, {
            "report_state": "rate_limited",
            "report_error": _("Vast.ai is rate limiting requests. Wait briefly before refreshing."),
        }, selector_context, status=429)
    except VastAIUnavailableError:
        return _render_report(request, {
            "report_state": "upstream_unavailable",
            "report_error": _("Vast.ai is temporarily unavailable. Try again later."),
        }, selector_context, status=502)
    except VastAIAPIError:
        return _render_report(request, {
            "report_state": "api_error",
            "report_error": _("Vast.ai returned an unexpected response. Try again later."),
        }, selector_context, status=502)
