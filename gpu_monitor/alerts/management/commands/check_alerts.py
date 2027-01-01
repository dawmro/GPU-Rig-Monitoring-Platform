"""Evaluate alert rules and email pending transitions.

Reads only ``Rig`` + ``LatestSnapshot`` (plus the alert tables). It must never query
the timeseries tables — a 60 s cron scanning them would be expensive, and
``alerts.E002`` fails the deploy if a timeseries model name appears in this file.
"""

import logging
from collections import defaultdict
from datetime import timedelta

from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.mail import EmailMessage
from django.core.management.base import BaseCommand
from django.db import transaction
from django.db.models import F
from django.template.loader import render_to_string
from django.urls import reverse
from django.utils import timezone
from django.utils.translation import gettext as _
from django.utils.translation import override

from alerts import rules as alert_rules
from alerts.models import AlertEvent, AlertRule, AlertState
from metrics_app.models import LatestSnapshot
from rigs.models import Rig

logger = logging.getLogger(__name__)

TRIGGERED = AlertEvent.EventType.TRIGGERED
RECOVERED = AlertEvent.EventType.RECOVERED
OK = AlertState.State.OK
PENDING = AlertState.State.PENDING
FIRING = AlertState.State.FIRING


def _format_value(value, unit):
    if value is None:
        return ''
    return f'{round(float(value), 1):g}{unit}'


class Command(BaseCommand):
    help = 'Evaluate alert rules against LatestSnapshot and email pending transitions.'

    def add_arguments(self, parser):
        parser.add_argument(
            '--dry-run', action='store_true',
            help='Print transitions without writing state or sending mail (rolled back).',
        )
        parser.add_argument('--verbose', action='store_true', help='Print each transition.')

    # ── Orchestration ────────────────────────────────────────────────────

    def handle(self, *args, **options):
        now = timezone.now()

        if options['dry_run']:
            with transaction.atomic():
                transitions = self._evaluate_all(now)
                self.stdout.write(f'[dry-run] {len(transitions)} transition(s)')
                for line in transitions:
                    self.stdout.write(f'[dry-run]   {line}')
                users_with_mail = (
                    AlertEvent.objects.filter(delivered=False)
                    .exclude(event_type=AlertEvent.EventType.SUPPRESSED)
                    .values_list('user_id', flat=True).distinct().count()
                )
                self.stdout.write(f'[dry-run] {users_with_mail} user(s) would receive mail')
                transaction.set_rollback(True)
            return

        transitions = self._evaluate_all(now)
        if options['verbose']:
            for line in transitions:
                self.stdout.write(line)

        users_sent, events_sent = self._send_pending()
        self.stdout.write(
            f'{len(transitions)} transition(s); {users_sent} mail(s) sent for {events_sent} event(s)'
        )

    def _evaluate_all(self, now):
        """Evaluate every user that has at least one enabled rule."""
        rule_rows = defaultdict(dict)
        for row in AlertRule.objects.all():
            rule_rows[row.user_id][row.rule_key] = row

        owner_ids = set(Rig.objects.values_list('owner_id', flat=True).distinct())
        if not owner_ids:
            return []

        transitions = []
        users = get_user_model().objects.filter(id__in=owner_ids).order_by('id')
        for user in users:
            rows = rule_rows.get(user.id, {})
            enabled = {
                key: spec
                for key, spec in alert_rules.RULES.items()
                if alert_rules.effective_enabled(spec, rows.get(key))
            }
            if not enabled:
                # A user with nothing checked is not evaluated at all — no rig or
                # snapshot queries for this user (FUTURE_FEATURES §1.3).
                continue
            with transaction.atomic():
                transitions.extend(self._evaluate_user(user, rows, enabled, now))
        return transitions

    def _evaluate_user(self, user, rows, enabled, now):
        rigs = list(Rig.objects.filter(owner=user))
        if not rigs:
            return []

        rig_uuids = [rig.uuid for rig in rigs]
        snapshots = {
            snapshot.rig_uuid: snapshot
            for snapshot in LatestSnapshot.objects.filter(rig_uuid__in=rig_uuids)
        }
        states = {
            (state.rule_key, state.rig_id, state.subject): state
            for state in AlertState.objects.filter(user=user)
        }

        transitions = []
        if 'rig_offline' in enabled:
            recovery_enabled = 'rig_recovered' in enabled
            for rig in rigs:
                transitions.extend(
                    self._eval_status(user, rig, states, now, recovery_enabled)
                )

        for rule_key, spec in enabled.items():
            if spec.is_status:
                continue
            row = rows.get(rule_key)
            for rig in rigs:
                if rig.status != Rig.Status.ONLINE:
                    # Metric rules skip non-online rigs: the snapshot may be hours old.
                    continue
                snapshot = snapshots.get(rig.uuid)
                if snapshot is None:
                    continue
                readings = spec.extract(snapshot)
                transitions.extend(
                    self._eval_metric(user, rig, spec, row, readings, states, now)
                )
        return transitions

    # ── Status rule (rig offline / recovered) ────────────────────────────

    def _eval_status(self, user, rig, states, now, recovery_enabled):
        transitions = []
        key = ('rig_offline', rig.uuid, '')
        state = states.get(key)

        if rig.status == Rig.Status.OFFLINE:
            if state is None:
                state = AlertState.objects.create(
                    user=user, rule_key='rig_offline', rig=rig, subject='',
                    state=FIRING, fired_at=now,
                )
                states[key] = state
                self._create_status_event(user, rig)
                transitions.append(f'rig_offline {rig.name}: firing')
            elif state.state != FIRING:
                state.state = FIRING
                state.fired_at = now
                state.resolved_at = None
                state.save()
                self._create_status_event(user, rig)
                transitions.append(f'rig_offline {rig.name}: firing')
        elif state is not None and state.state == FIRING:
            state.state = OK
            state.resolved_at = now
            state.save()
            outcome = self._cancel_or_recover(
                user, 'rig_offline', rig, '', allow_recovery=recovery_enabled
            )
            transitions.append(f'rig_offline {rig.name}: {outcome or "resolved"}')
        return transitions

    def _create_status_event(self, user, rig):
        AlertEvent.objects.create(
            user=user, rule_key='rig_offline', rig=rig, subject='',
            event_type=TRIGGERED, value=None,
            message=f'Rig offline: {rig.name}', delivered=False,
        )

    # ── Threshold rules ──────────────────────────────────────────────────

    def _eval_metric(self, user, rig, spec, row, readings, states, now):
        transitions = []
        threshold = alert_rules.effective_threshold(spec, row)
        clear_margin = spec.threshold.clear_margin
        duration = timedelta(seconds=spec.duration_s)
        reading_map = dict(readings)
        subject_suffix = lambda subject: f' [{subject}]' if subject else ''

        # Subjects that vanished from the snapshot (GPU pulled, disk unplugged):
        # close the state silently so removed hardware cannot stay firing forever.
        for (rule_key, rig_id, subject), state in list(states.items()):
            if rule_key != spec.key or rig_id != rig.uuid or subject in reading_map:
                continue
            if state.state != OK:
                state.state = OK
                state.resolved_at = now
                state.breach_since = None
                state.save()
                self._cancel_or_recover(user, spec.key, rig, subject, allow_recovery=False)
                transitions.append(
                    f'{spec.key} {rig.name}{subject_suffix(subject)}: resolved (subject gone)'
                )

        for subject, value in readings:
            key = (spec.key, rig.uuid, subject)
            state = states.get(key)
            current = state.state if state else OK

            if current == OK:
                if value >= threshold:
                    if state is None:
                        state = AlertState(
                            user=user, rule_key=spec.key, rig=rig, subject=subject
                        )
                        states[key] = state
                    state.breach_since = now
                    state.last_value = value
                    state.resolved_at = None
                    if spec.duration_s:
                        state.state = PENDING
                        state.save()
                    else:
                        state.state = FIRING
                        state.fired_at = now
                        state.save()
                        self._create_metric_event(user, spec, rig, subject, value, threshold)
                        transitions.append(
                            f'{spec.key} {rig.name}{subject_suffix(subject)}: firing'
                        )
                elif state is not None:
                    state.last_value = value
                    state.save(update_fields=['last_value', 'updated_at'])

            elif current == PENDING:
                state.last_value = value
                if value < threshold:
                    # Cleared before the duration elapsed: nothing was ever sent.
                    state.state = OK
                    state.breach_since = None
                    state.save()
                elif state.breach_since is not None and now - state.breach_since >= duration:
                    state.state = FIRING
                    state.fired_at = now
                    state.save()
                    self._create_metric_event(user, spec, rig, subject, value, threshold)
                    transitions.append(
                        f'{spec.key} {rig.name}{subject_suffix(subject)}: firing'
                    )
                else:
                    if state.breach_since is None:
                        state.breach_since = now
                        state.save()
                    else:
                        state.save(update_fields=['last_value', 'updated_at'])

            else:  # FIRING
                state.last_value = value
                if value < threshold - clear_margin:
                    state.state = OK
                    state.breach_since = None
                    state.resolved_at = now
                    state.save()
                    outcome = self._cancel_or_recover(
                        user, spec.key, rig, subject, allow_recovery=True, value=value
                    )
                    transitions.append(
                        f'{spec.key} {rig.name}{subject_suffix(subject)}: {outcome or "resolved"}'
                    )
                else:
                    state.save(update_fields=['last_value', 'updated_at'])

        return transitions

    def _create_metric_event(self, user, spec, rig, subject, value, threshold):
        unit = spec.threshold.unit if spec.threshold else ''
        AlertEvent.objects.create(
            user=user, rule_key=spec.key, rig=rig, subject=subject,
            event_type=TRIGGERED, value=value,
            message=(
                f'{spec.label}: {_format_value(value, unit)} >= '
                f'{_format_value(threshold, unit)} on {rig.name}'
            ),
            delivered=False,
        )

    def _cancel_or_recover(self, user, rule_key, rig, subject, allow_recovery, value=None):
        """Close the open episode: drop an undelivered trigger, else queue recovery."""
        trigger = (
            AlertEvent.objects.filter(
                user=user, rule_key=rule_key, rig=rig, subject=subject,
                event_type=TRIGGERED,
            )
            .order_by('-created_at')
            .first()
        )
        if trigger is None:
            return None
        if not trigger.delivered:
            # The user never heard about the problem — do not tell them it cleared.
            trigger.delete()
            return 'cancelled'
        if not allow_recovery:
            return None
        spec = alert_rules.RULES.get(rule_key)
        unit = spec.threshold.unit if spec and spec.threshold else ''
        value_text = _format_value(value, unit)
        if rule_key == 'rig_offline':
            message = f'Rig back online: {rig.name}'
        else:
            message = f'{rule_key} recovered'
            if value_text:
                message += f' ({value_text})'
            message += f' on {rig.name}'
        AlertEvent.objects.create(
            user=user, rule_key=rule_key, rig=rig, subject=subject,
            event_type=RECOVERED, value=value, message=message, delivered=False,
        )
        return 'recovered'

    # ── Mail send pass ───────────────────────────────────────────────────

    def _send_pending(self):
        pending = list(
            AlertEvent.objects.filter(delivered=False)
            .exclude(event_type=AlertEvent.EventType.SUPPRESSED)
            .select_related('user', 'rig')
            .order_by('user_id', 'created_at')
        )
        by_user = defaultdict(list)
        for event in pending:
            by_user[event.user_id].append(event)

        users_sent = 0
        events_sent = 0
        for events in by_user.values():
            user = events[0].user
            if self._send_user_mail(user, events):
                users_sent += 1
                events_sent += len(events)
        return users_sent, events_sent

    def _send_user_mail(self, user, events):
        language = user.language or settings.LANGUAGE_CODE
        with override(language):
            context = self._mail_context(user, events)
            subject = render_to_string('alerts/alert_email_subject.txt', context).strip()
            body = render_to_string('alerts/alert_email.txt', context)

        event_ids = [event.pk for event in events]
        try:
            EmailMessage(subject, body, settings.DEFAULT_FROM_EMAIL, [user.email]).send()
        except Exception as exc:  # SMTP error, malformed address, bad header
            logger.exception('alert mail to user %s failed', user.pk)
            AlertEvent.objects.filter(pk__in=event_ids).update(
                attempts=F('attempts') + 1, error=str(exc)[:500]
            )
            return False

        AlertEvent.objects.filter(pk__in=event_ids).update(
            delivered=True, attempts=F('attempts') + 1, error=''
        )
        return True

    def _mail_context(self, user, events):
        rule_rows = {row.rule_key: row for row in AlertRule.objects.filter(user=user)}
        items = []
        rig_names = []
        for event in events:
            spec = alert_rules.RULES.get(event.rule_key)
            row = rule_rows.get(event.rule_key)
            is_status = event.rule_key == 'rig_offline'
            if is_status and event.event_type == RECOVERED:
                # A status episode's recovery is named after what the operator
                # sees ("Rig back online"), not "Rig offline: Cleared".
                label = _(alert_rules.RULES['rig_recovered'].label)
            else:
                label = _(spec.label) if spec else event.rule_key
            # Status rules already say what happened; no Alert/Cleared suffix.
            kind_label = ''
            if not is_status:
                kind_label = _('Alert') if event.event_type == TRIGGERED else _('Cleared')
            unit = spec.threshold.unit if spec and spec.threshold else ''

            kind, subject_value = alert_rules.split_subject(event.subject)
            if kind == 'gpu':
                subject_label = _('GPU %(index)s') % {'index': subject_value}
            elif kind == 'disk':
                subject_label = _('disk %(device)s') % {'device': subject_value}
            else:
                subject_label = ''

            value_text = _format_value(event.value, unit)
            threshold_text = _format_value(
                alert_rules.effective_threshold(spec, row) if spec and spec.threshold else None,
                unit,
            )

            line = event.rig.name
            if subject_label:
                line += f' / {subject_label}'
            line += f' — {label}'
            if kind_label:
                line += f': {kind_label}'
            if value_text:
                line += f' — {value_text}'
                if threshold_text:
                    line += f' ({_("threshold")} {threshold_text})'
            line += f' — {event.created_at.strftime("%Y-%m-%d %H:%M UTC")}'

            url = ''
            if settings.SITE_URL:
                url = f'{settings.SITE_URL}{reverse("dashboard:rig-detail", args=[event.rig.uuid])}'

            items.append({
                'rig': event.rig.name,
                'rule': label,
                'value_text': value_text,
                'line': line,
                'url': url,
            })
            if event.rig.name not in rig_names:
                rig_names.append(event.rig.name)

        if len(rig_names) > 2:
            rig_summary = f'{rig_names[0]}, {rig_names[1]} (+{len(rig_names) - 2})'
        else:
            rig_summary = ', '.join(rig_names)

        return {
            'items': items,
            'single': items[0] if len(items) == 1 else None,
            'rig_summary': rig_summary,
            'site_url': settings.SITE_URL,
        }