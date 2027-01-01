"""Shared localized text for alert events (mail lines and dashboard bell)."""

from django.utils.translation import gettext as _

from alerts import rules as alert_rules


def format_value(value, unit):
    if value is None:
        return ''
    return f'{round(float(value), 1):g}{unit}'


def event_display(event, rule_row=None):
    """Localized display fields for one AlertEvent.

    Used by both the email body line and the dashboard bell list, so the wording
    cannot drift between them. Call inside ``translation.override(...)`` when
    rendering for a specific user language.

    Returns dict: label, kind, subject, value_text, threshold_text, line.
    """
    spec = alert_rules.RULES.get(event.rule_key)
    is_status = event.rule_key == 'rig_offline'

    if is_status and event.event_type == 'recovered':
        # A status episode's recovery is named after what the operator sees
        # ("Rig back online"), not "Rig offline: Cleared".
        label = _(alert_rules.RULES['rig_recovered'].label)
    else:
        label = _(spec.label) if spec else event.rule_key

    # Status rules already say what happened; no Alert/Cleared suffix for them.
    kind = ''
    if not is_status:
        kind = _('Alert') if event.event_type == 'triggered' else _('Cleared')

    subject_label = ''
    if event.subject:
        subject_kind, subject_value = alert_rules.split_subject(event.subject)
        if subject_kind == 'gpu':
            subject_label = _('GPU %(index)s') % {'index': subject_value}
        elif subject_kind == 'disk':
            subject_label = _('disk %(device)s') % {'device': subject_value}

    unit = spec.threshold.unit if spec and spec.threshold else ''
    value_text = format_value(event.value, unit)
    threshold_text = format_value(
        alert_rules.effective_threshold(spec, rule_row) if spec and spec.threshold else None,
        unit,
    )

    line = event.rig.name
    if subject_label:
        line += f' / {subject_label}'
    line += f' — {label}'
    if kind:
        line += f': {kind}'
    if value_text:
        line += f' — {value_text}'
        if threshold_text:
            line += f' ({_("threshold")} {threshold_text})'
    line += f' — {event.created_at.strftime("%Y-%m-%d %H:%M UTC")}'

    return {
        'label': label,
        'kind': kind,
        'subject': subject_label,
        'value_text': value_text,
        'threshold_text': threshold_text,
        'line': line,
    }