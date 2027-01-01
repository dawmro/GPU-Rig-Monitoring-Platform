"""Dashboard alert bell: unseen AlertEvent rows with a Clear action.

The bell polls its badge every 60 s and refreshes the event list when opened.
Clear only marks events seen (``seen_at``) — rows stay in the table as history,
and alerting itself is untouched.
"""

import re

from django.contrib.auth.decorators import login_required
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_POST

from alerts.models import AlertEvent, AlertRule
from alerts.presentation import event_display

BELL_EVENT_LIMIT = 20
DEFAULT_BELL_ID = 'alert-bell'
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