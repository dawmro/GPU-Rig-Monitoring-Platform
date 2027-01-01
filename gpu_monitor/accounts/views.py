import secrets
from decimal import Decimal
from django.db import models, transaction
from django.shortcuts import render, redirect, get_object_or_404
from django.contrib.auth import login, logout, authenticate
from django.contrib.auth.decorators import login_required
from django.contrib import messages
from django.http import HttpResponse
from django.utils import timezone
from django.utils.translation import gettext as _
from .models import ApiKey, User
from alerts import rules as alert_rules
from alerts.models import AlertRule
from audit.middleware import log_audit_event
from rigs.models import Rig, RigTag

from vast_ai.models import VastAIConnection
from vast_ai.services.security import (
    VastAIEncryptionNotConfigured,
    VastAICredentialNeedsReconnect,
)
from vast_ai.services.api import (
    VastAIAuthenticationError,
    VastAIAPIError,
    validate_vast_ai_token,
)


def register_view(request):
    """User registration page. First user becomes admin automatically."""
    if request.user.is_authenticated:
        return redirect('dashboard:rig-list')

    if request.method == 'POST':
        email = request.POST.get('email', '').strip().lower()
        password = request.POST.get('password', '')
        password_confirm = request.POST.get('password_confirm', '')

        # Validation
        if not email or not password:
            messages.error(request, _('Email and password are required'))
            return render(request, 'accounts/register.html')

        if password != password_confirm:
            messages.error(request, _('Passwords do not match'))
            return render(request, 'accounts/register.html')

        if len(password) < 8:
            messages.error(request, _('Password must be at least 8 characters'))
            return render(request, 'accounts/register.html')

        if User.objects.filter(email=email).exists():
            messages.error(request, _('An account with this email already exists'))
            return render(request, 'accounts/register.html')

        # Create user — first user becomes admin
        is_first_user = User.objects.count() == 0
        user = User.objects.create_user(
            username=email,
            email=email,
            password=password,
            is_staff=is_first_user,
        )

        log_audit_event(request, 'user.registered', 'User', user.id, {
            'email': email,
            'is_admin': is_first_user,
        })

        # Log the user in
        login(request, user)
        messages.success(request, _('Account created successfully!'))
        return redirect('dashboard:rig-list')

    return render(request, 'accounts/register.html')


def login_view(request):
    if request.method == 'POST':
        email = request.POST.get('email', '')
        password = request.POST.get('password', '')
        user = authenticate(request, username=email, password=password)
        if user is not None:
            login(request, user)
            x_forwarded_for = request.META.get('HTTP_X_FORWARDED_FOR')
            ip = x_forwarded_for.split(',')[0].strip() if x_forwarded_for else request.META.get('REMOTE_ADDR')
            log_audit_event(request, 'user.session.login', 'User', user.id, {
                'ip': ip,
            })
            return redirect('dashboard:rig-list')
        else:
            log_audit_event(request, 'user.login.failed', 'User', None, {
                'attempted_email': email[:100],
            })
            messages.error(request, _('Invalid email or password'))
    return render(request, 'accounts/login.html')


def logout_view(request):
    if request.user.is_authenticated:
        log_audit_event(request, 'user.session.logout', 'User', request.user.id, {})
    logout(request)
    return redirect('accounts:login')


@login_required
def api_keys(request):
    keys = ApiKey.objects.filter(user=request.user).annotate(
        rig_count=models.Count('enrolled_rigs')
    ).prefetch_related(
        models.Prefetch('enrolled_rigs', queryset=Rig.objects.only('uuid', 'name', 'status'))
    )
    return render(request, 'accounts/api_keys.html', {'keys': keys})


@login_required
def create_api_key(request):
    if request.method == 'POST':
        name = request.POST.get('name', '').strip()
        if not name:
            messages.error(request, _('Key name is required'))
            return redirect('accounts:api-keys')

        api_key, plaintext = ApiKey.create_key(
            user=request.user,
            name=name,
            base_name=name,
        )

        log_audit_event(request, 'apikey.created', 'ApiKey', api_key.id,
                       {'name': name, 'key_prefix': plaintext[:8], 'plaintext': plaintext})

        return render(request, 'accounts/_key_reveal.html', {
            'key': api_key,
            'plaintext': plaintext,
        })

    return redirect('accounts:api-keys')


@login_required
def revoke_api_key(request, key_id):
    if request.method == 'POST':
        key = get_object_or_404(ApiKey, id=key_id, user=request.user)
        key.is_active = False
        key.revoked_at = timezone.now()
        key.save(update_fields=['is_active', 'revoked_at'])

        log_audit_event(request, 'apikey.revoked', 'ApiKey', key.id, {'name': key.name})

        if request.headers.get('HX-Request'):
            key.rig_count = key.enrolled_rigs.count()
            return render(request, 'accounts/_key_row.html', {'key': key})
        messages.success(request, _('Key "%(name)s" revoked') % {'name': key.name})
    return redirect('accounts:api-keys')


@login_required
def delete_api_key(request, key_id):
    if request.method == 'POST':
        key = get_object_or_404(ApiKey, id=key_id, user=request.user)
        if key.is_active:
            messages.error(request, _('Cannot delete an active key. Revoke it first.'))
            return redirect('accounts:api-keys')
        name = key.name
        key.delete()
        log_audit_event(request, 'apikey.deleted', 'ApiKey', key_id, {'name': name})
        if request.headers.get('HX-Request'):
            return HttpResponse('')
        messages.success(request, _('Key "%(name)s" deleted permanently') % {'name': name})
    return redirect('accounts:api-keys')


def _generate_transfer_name(base_name, target_user):
    """Generate a unique name for a transferred key in the target user's namespace.

    Uses base_name (always clean, never has transfer suffixes) as the starting point.
    If the target user already has a key with that name, appends an incrementing counter.
    The result is truncated to 255 chars max.
    """
    # Fallback to key's current name if base_name is empty (legacy keys)
    effective_base = base_name or 'key'

    new_name = effective_base

    # Handle collision with incrementing counter
    counter = 1
    final_name = new_name
    while ApiKey.objects.filter(user=target_user, name=final_name).exists():
        final_name = f"{effective_base}-{counter}"
        counter += 1

    # Truncate to 255 chars max (reserve space for collision suffix)
    if len(final_name) > 255:
        # Reserve for "-999" = 4 chars
        base_truncated = effective_base[:255 - 4]
        final_name = base_truncated
        counter = 1
        while ApiKey.objects.filter(user=target_user, name=final_name).exists():
            final_name = f"{base_truncated}-{counter}"
            counter += 1

    return final_name[:255]


@login_required
def admin_transfer_keys(request):
    if not request.user.is_staff:
        messages.error(request, _('Only staff users can transfer API keys.'))
        return redirect('accounts:api-keys')

    source_user_id = request.GET.get('source_user_id') or request.POST.get('source_user_id')
    source_user = None
    source_keys = None

    # Step 1: Source user selected — load their keys
    if source_user_id:
        source_user = get_object_or_404(User, id=source_user_id)
        source_keys = ApiKey.objects.filter(user=source_user).annotate(
            rig_count=models.Count('enrolled_rigs')
        ).prefetch_related(
            models.Prefetch('enrolled_rigs', queryset=Rig.objects.only('uuid', 'name', 'status'))
        ).order_by('-created_at')

    # Step 2: Transfer submitted
    if request.method == 'POST' and source_user:
        key_ids = request.POST.getlist('key_ids')
        target_user_id = request.POST.get('target_user_id')

        if not key_ids:
            messages.error(request, _('Select at least one key to transfer.'))
        elif not target_user_id:
            messages.error(request, _('Select a target user.'))
        else:
            target_user = get_object_or_404(User, id=target_user_id)

            if target_user == source_user:
                messages.error(request, _('Cannot transfer to the same user.'))
            else:
                # Re-fetch keys and verify they still belong to source user (concurrency protection)
                keys = ApiKey.objects.filter(id__in=key_ids, user=source_user)
                transferred = 0

                for key in keys:
                    new_name = _generate_transfer_name(key.base_name, target_user)

                    old_user = key.user
                    key.user = target_user
                    key.name = new_name
                    key.transfer_count = key.transfer_count + 1
                    key.save(update_fields=['user', 'name', 'transfer_count'])

                    # Update rig ownership and clear tags (tags are per-user)
                    rigs = Rig.objects.filter(enrolled_by_api_key=key)
                    rig_count = rigs.update(owner=target_user)
                    for rig in rigs:
                        rig.tags.clear()
                        # Invalidate cached rig data (owner changed; old owner's
                        # cached permission check would be wrong, and new owner
                        # needs the new owner_id).
                        from dashboard.views import invalidate_rig_cache
                        invalidate_rig_cache(rig.uuid)

                    log_audit_event(request, 'apikey.transferred', 'ApiKey', key.id, {
                        'name': key.name,
                        'from_user': old_user.id,
                        'from_user_email': old_user.email,
                        'to_user': target_user.id,
                        'to_user_email': target_user.email,
                        'rig_count': rig_count,
                    })
                    transferred += 1

                messages.success(
                    request,
                    _('Transferred %(count)d key(s) from %(source)s to %(target)s.') % {
                        'count': transferred,
                        'source': source_user.email,
                        'target': target_user.email,
                    }
                )
                return redirect('accounts:admin-transfer-keys')

    all_users = User.objects.order_by('email')
    return render(request, 'accounts/admin_transfer_keys.html', {
        'all_users': all_users,
        'source_user': source_user,
        'source_keys': source_keys,
    })


@login_required
def reactivate_api_key(request, key_id):
    if request.method == 'POST':
        key = get_object_or_404(ApiKey, id=key_id, user=request.user)
        if key.is_active:
            messages.error(request, _('Key is already active.'))
            return redirect('accounts:api-keys')
        key.is_active = True
        key.revoked_at = None
        key.save(update_fields=['is_active', 'revoked_at'])
        log_audit_event(request, 'apikey.reactivated', 'ApiKey', key.id, {'name': key.name})
        if request.headers.get('HX-Request'):
            key.rig_count = key.enrolled_rigs.count()
            return render(request, 'accounts/_key_row.html', {'key': key})
        messages.success(request, _('Key "%(name)s" reactivated') % {'name': key.name})
    return redirect('accounts:api-keys')


def _alert_rule_sections(user):
    """Group the rule catalog for the Profile page with the user's saved choices."""
    rows = {row.rule_key: row for row in AlertRule.objects.filter(user=user)}
    sections = []
    for group_key, group_label in alert_rules.GROUPS:
        group_rules = []
        for key, spec in alert_rules.RULES.items():
            if spec.group != group_key:
                continue
            row = rows.get(key)
            item = {
                'spec': spec,
                'label': _(spec.label),
                'description': _(spec.description),
                'enabled': alert_rules.effective_enabled(spec, row),
                'has_threshold': spec.threshold is not None,
            }
            if spec.threshold is not None:
                item.update({
                    'threshold': alert_rules.effective_threshold(spec, row),
                    'min': spec.threshold.min,
                    'max': spec.threshold.max,
                    'unit': spec.threshold.unit,
                })
            group_rules.append(item)
        if group_rules:
            sections.append({'key': group_key, 'label': _(group_label), 'rules': group_rules})
    return sections


def _update_alert_rules(request):
    """Validate and store the alert rule selection; nothing is saved on any error."""
    parsed = []
    errors = []
    for key, spec in alert_rules.RULES.items():
        enabled = request.POST.get(f'rule_{key}_enabled') == 'on'
        threshold = None
        if spec.threshold is not None:
            raw = request.POST.get(f'rule_{key}_threshold', '').strip()
            if raw == '':
                threshold = spec.threshold.default
            else:
                try:
                    threshold = float(raw)
                except (TypeError, ValueError):
                    errors.append(_(
                        'Alert threshold for %(rule)s must be a number'
                    ) % {'rule': _(spec.label)})
                    continue
                if not spec.threshold.min <= threshold <= spec.threshold.max:
                    errors.append(_(
                        'Alert threshold for %(rule)s must be between %(min)s and %(max)s%(unit)s'
                    ) % {
                        'rule': _(spec.label),
                        'min': f'{spec.threshold.min:g}',
                        'max': f'{spec.threshold.max:g}',
                        'unit': spec.threshold.unit,
                    })
                    continue
        parsed.append((key, enabled, threshold))

    if errors:
        for message in errors:
            messages.error(request, message)
        return

    with transaction.atomic():
        for key, enabled, threshold in parsed:
            AlertRule.objects.update_or_create(
                user=request.user,
                rule_key=key,
                defaults={'is_enabled': enabled, 'threshold': threshold},
            )

    log_audit_event(
        request,
        'alerts.rules_updated',
        'User',
        request.user.id,
        {'enabled_rules': [key for key, enabled, _threshold in parsed if enabled]},
    )
    messages.success(request, _('Alert rules updated'))


@login_required
def profile_view(request):
    """User profile page — view info, change password, configure power settings, manage Vast.ai connection."""
    if request.method == 'POST':
        action = request.POST.get('action')

        if action == 'change_password':
            current = request.POST.get('current_password', '')
            new = request.POST.get('new_password', '')
            confirm = request.POST.get('confirm_password', '')

            if not request.user.check_password(current):
                messages.error(request, _('Current password is incorrect'))
            elif new != confirm:
                messages.error(request, _('New passwords do not match'))
            elif len(new) < 8:
                messages.error(request, _('Password must be at least 8 characters'))
            else:
                request.user.set_password(new)
                request.user.save()
                log_audit_event(request, 'user.password_changed', 'User', request.user.id, {})
                messages.success(request, _('Password changed successfully'))
                from django.contrib.auth import update_session_auth_hash
                update_session_auth_hash(request, request.user)

        elif action == 'update_power_settings':
            try:
                rate = request.POST.get('electricity_rate_kwh', '').strip()
                if rate:
                    rate_val = float(rate)
                    if rate_val < 0 or rate_val > 10:
                        messages.error(request, _('Electricity rate must be between 0 and 10 $/kWh'))
                    else:
                        request.user.electricity_rate_kwh = rate_val
                        request.user.save(update_fields=['electricity_rate_kwh'])
                        log_audit_event(request, 'user.power_settings_changed', 'User', request.user.id, {'rate': rate_val})
                        messages.success(request, _('Power settings updated successfully'))
                else:
                    request.user.electricity_rate_kwh = Decimal('0.3300')
                    request.user.save(update_fields=['electricity_rate_kwh'])
                    log_audit_event(request, 'user.power_settings_changed', 'User', request.user.id, {'rate': Decimal('0.3300')})
                    messages.success(request, _('Power settings reset to default (0.3300 $/kWh)'))
            except (ValueError, TypeError):
                messages.error(request, _('Invalid electricity rate format — please enter a number (e.g. 0.12)'))

        elif action == 'update_alert_rules':
            _update_alert_rules(request)

        elif action == 'update_vast_ai_token':
            submitted_token = request.POST.get('vast_ai_token', '').strip()

            if not submitted_token:
                messages.error(
                    request,
                    _("Enter a Vast.ai API token. Leave the field empty only "
                      "when you do not intend to replace the saved token."),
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
                    messages.success(request, _("Vast.ai account connected successfully."))

                except VastAIAuthenticationError:
                    messages.error(
                        request,
                        _("Vast.ai rejected this token. The existing saved token was not changed."),
                    )
                except VastAIAPIError:
                    messages.error(
                        request,
                        _("Could not validate the token with Vast.ai. Please try again later."),
                    )
                except VastAIEncryptionNotConfigured:
                    messages.error(
                        request,
                        _("Vast.ai credential encryption is not configured on this server."),
                    )

        elif action == 'remove_vast_ai_connection':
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
            messages.success(request, _("Vast.ai connection removed."))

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

    return render(request, 'accounts/profile.html', {
        "vast_ai_state": vast_ai_state,
        "vast_ai_last_validated_at": last_validated_at,
        "alert_rule_sections": _alert_rule_sections(request.user),
    })


# ── Tag CRUD (no HTMX, plain form posts) ──────────────────────────────────

@login_required
def tags(request):
    """List all tags for the current user."""
    user_tags = RigTag.objects.filter(user=request.user).order_by('name')
    return render(request, 'accounts/tags.html', {'tags': user_tags})


@login_required
def create_tag(request):
    """Create a new tag. Plain form POST, redirect on success."""
    if request.method == 'POST':
        name = request.POST.get('name', '').strip()
        color = request.POST.get('color', '#6B7280').strip()
        if not name:
            messages.error(request, _('Tag name is required'))
        elif not color.startswith('#') or len(color) != 7:
            messages.error(request, _('Invalid color format'))
        else:
            tag, created = RigTag.objects.get_or_create(
                user=request.user,
                name=name[:100],
                defaults={'color': color},
            )
            if created:
                log_audit_event(request, 'tag.created', 'RigTag', tag.id,
                                {'name': tag.name, 'color': tag.color})
                messages.success(request, _('Tag "%(name)s" created') % {'name': tag.name})
            else:
                messages.error(request, _('Tag "%(name)s" already exists') % {'name': name})
    return redirect('accounts:tags')


@login_required
def update_tag(request, tag_id):
    """Update an existing tag. Plain form POST, redirect on success."""
    if request.method == 'POST':
        tag = get_object_or_404(RigTag, id=tag_id, user=request.user)
        name = request.POST.get('name', '').strip()
        color = request.POST.get('color', '').strip()
        if name:
            tag.name = name[:100]
        if color and color.startswith('#') and len(color) == 7:
            tag.color = color
        tag.save(update_fields=['name', 'color'])
        log_audit_event(request, 'tag.updated', 'RigTag', tag.id,
                        {'name': tag.name, 'color': tag.color})
        messages.success(request, _('Tag "%(name)s" updated') % {'name': tag.name})
    return redirect('accounts:tags')


@login_required
def delete_tag(request, tag_id):
    """Delete a tag. Plain form POST, redirect on success."""
    if request.method == 'POST':
        tag = get_object_or_404(RigTag, id=tag_id, user=request.user)
        log_audit_event(request, 'tag.deleted', 'RigTag', tag.id, {'name': tag.name})
        tag.delete()
        messages.success(request, _('Tag "%(name)s" deleted') % {'name': tag.name})
    return redirect('accounts:tags')
