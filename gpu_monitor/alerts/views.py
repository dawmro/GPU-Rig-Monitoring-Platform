"""Dashboard alert bell: unseen AlertEvent rows with a Clear action.

The bell polls its badge every 60 s and refreshes the event list when opened.
Clear only marks events seen (``seen_at``) — rows stay in the table as history,
and alerting itself is untouched.
"""

import re

from django.contrib.auth.decorators import login_required
from django.core.paginator import Paginator
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.translation import gettext as _
from django.views.decorators.http import require_POST

from alerts import rules as alert_rules
from alerts.models import AlertEvent, AlertRule
from alerts.presentation import event_display
from rigs.models import Rig

BELL_EVENT_LIMIT = 20
DEFAULT_BELL_ID = 'alert-bell'
HISTORY_PAGE_SIZE = 50
_BELL_ID_RE = re.compile(r'^alert-bell(-[a-z]+)?$')


def _bell_id(data):
    value = data.get('bell_id', '')
    if _BELL_ID_RE.match(value):
        return value
    return DEFAULT_BELL_ID


def _bell_context(user, bell_id):
    unseen = AlertEvent.objects.filter(user=user, seen_at__isnull=True)
    unseen_count = unseen.count()
    rule_rows = {row.rule_key: row for row in AlertRule.objects.filter(user=user)}
    events = []
    for event in unseen.select_related('rig').order_by('-created_at')[:BELL_EVENT_LIMIT]:
        display = event_display(event, rule_rows.get(event.rule_key))
        events.append({
            'line': display['line'],
            'rig_url': reverse('dashboard:rig-detail', args=[event.rig_id]),
        })
    return {
        'bell_id': bell_id,
        'unseen_count': unseen_count,
        'events': events,
        'has_more_events': unseen_count > len(events),
    }


@login_required
def bell(request):
    bell_id = _bell_id(request.GET)
    return render(request, 'alerts/_alert_bell.html', _bell_context(request.user, bell_id))


@login_required
def bell_count(request):
    bell_id = _bell_id(request.GET)
    unseen_count = AlertEvent.objects.filter(user=request.user, seen_at__isnull=True).count()
    return render(request, 'alerts/_alert_bell_badge.html',
                  {'bell_id': bell_id, 'unseen_count': unseen_count})


@login_required
def bell_list(request):
    bell_id = _bell_id(request.GET)
    return render(request, 'alerts/_alert_bell_list.html',
                  _bell_context(request.user, bell_id))


@login_required
@require_POST
def clear_alerts(request):
    bell_id = _bell_id(request.POST)
    AlertEvent.objects.filter(user=request.user, seen_at__isnull=True).update(
        seen_at=timezone.now())
    if request.headers.get('HX-Request'):
        return render(request, 'alerts/_alert_bell.html',
                      _bell_context(request.user, bell_id))
    return redirect('dashboard:rig-list')

@login_required
def history(request):
    """Per-user alert history: every AlertEvent row, newest first, with filters."""
    events = AlertEvent.objects.filter(user=request.user).select_related('rig')

    rigs = list(Rig.objects.filter(owner=request.user).order_by('name'))
    rig_filter = request.GET.get('rig', '')
    if rig_filter not in {str(rig.uuid) for rig in rigs}:
        rig_filter = ''
    if rig_filter:
        events = events.filter(rig_id=rig_filter)

    rule_filter = request.GET.get('rule', '')
    if rule_filter not in alert_rules.RULES:
        rule_filter = ''
    if rule_filter:
        events = events.filter(rule_key=rule_filter)

    type_filter = request.GET.get('type', '')
    if type_filter not in (AlertEvent.EventType.TRIGGERED,
                           AlertEvent.EventType.RECOVERED):
        type_filter = ''
    if type_filter:
        events = events.filter(event_type=type_filter)

    seen_filter = request.GET.get('seen', '')
    if seen_filter == 'unseen':
        events = events.filter(seen_at__isnull=True)
    elif seen_filter == 'seen':
        events = events.filter(seen_at__isnull=False)
    else:
        seen_filter = ''

    events = events.order_by('-created_at', '-id')
    paginator = Paginator(events, HISTORY_PAGE_SIZE)
    page = paginator.get_page(request.GET.get('page', 1))

    rule_rows = {row.rule_key: row for row in AlertRule.objects.filter(user=request.user)}
    rows = []
    for event in page:
        rows.append({
            'event': event,
            'display': event_display(event, rule_rows.get(event.rule_key)),
            'type_label': (
                _('Triggered') if event.event_type == AlertEvent.EventType.TRIGGERED
                else _('Recovered')
            ),
        })

    params = request.GET.copy()
    params.pop('page', None)

    return render(request, 'alerts/history.html', {
        'events': page,
        'rows': rows,
        'rigs': rigs,
        'rig_filter': rig_filter,
        'rule_filter': rule_filter,
        'type_filter': type_filter,
        'seen_filter': seen_filter,
        'rule_options': [
            {'key': key, 'label': _(spec.label)}
            for key, spec in alert_rules.RULES.items()
        ],
        'event_types': [
            {'value': AlertEvent.EventType.TRIGGERED, 'label': _('Triggered')},
            {'value': AlertEvent.EventType.RECOVERED, 'label': _('Recovered')},
        ],
        'query_string': params.urlencode(),
    })
