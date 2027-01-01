"""System checks for the alert rule catalog.

Defense for two failure classes the codebase can otherwise hit silently:
  E001 — a misconfigured catalog rule (bad bounds, missing extractor) evaluates to
         "fired nothing" without any error at run time.
  E002 — check_alerts is a 60 s cron; reading MetricSnapshot / GPUMetric /
         StorageMetric there would turn a cheap snapshot scan into an expensive
         timeseries scan. The source is scanned so the import cannot creep in.
"""

import re
from pathlib import Path

from django.core.checks import Error, register

_KEY_RE = re.compile(r'^[a-z][a-z0-9_]*$')

# Tables check_alerts must never read (they are the expensive timeseries tables).
FORBIDDEN_SOURCE_TOKENS = ('MetricSnapshot', 'GPUMetric', 'StorageMetric')
SCANNED_SOURCES = ('rules.py', 'management/commands/check_alerts.py')


@register('alerts')
def check_rule_catalog(app_configs, **kwargs):
    """Validate the rule catalog definitions (alerts.E001)."""
    from alerts import rules

    errors = []
    group_keys = {key for key, _label in rules.GROUPS}

    for key, spec in rules.RULES.items():
        if not _KEY_RE.match(key):
            errors.append(Error(
                f'Alert rule key {key!r} is not a lowercase identifier',
                hint='Use lowercase letters, digits and underscores only',
                obj=f'alerts.rules.RULES[{key!r}]',
                id='alerts.E001',
            ))
        if spec.key != key:
            errors.append(Error(
                f'Alert rule {key!r} has mismatched spec.key={spec.key!r}',
                hint='RuleSpec.key must equal its key in RULES',
                obj=f'alerts.rules.RULES[{key!r}]',
                id='alerts.E001',
            ))
        if not spec.label or not spec.description:
            errors.append(Error(
                f'Alert rule {key!r} is missing a label or description',
                hint='Both are shown in the Profile page and used as msgids',
                obj=f'alerts.rules.RULES[{key!r}]',
                id='alerts.E001',
            ))
        if spec.group not in group_keys:
            errors.append(Error(
                f'Alert rule {key!r} uses unknown group {spec.group!r}',
                hint=f'Use one of: {", ".join(sorted(group_keys))}',
                obj=f'alerts.rules.RULES[{key!r}]',
                id='alerts.E001',
            ))
        if not isinstance(spec.default_enabled, bool):
            errors.append(Error(
                f'Alert rule {key!r} default_enabled must be a bool',
                hint='Set default_enabled=True or False',
                obj=f'alerts.rules.RULES[{key!r}]',
                id='alerts.E001',
            ))
        if spec.duration_s < 0:
            errors.append(Error(
                f'Alert rule {key!r} has negative duration_s={spec.duration_s}',
                hint='Use 0 to fire on the first observation',
                obj=f'alerts.rules.RULES[{key!r}]',
                id='alerts.E001',
            ))

        has_extract = callable(spec.extract)
        if spec.is_status and (has_extract or spec.threshold is not None):
            errors.append(Error(
                f'Status rule {key!r} must not define a threshold or extractor',
                hint='Status rules evaluate Rig.status, not a snapshot field',
                obj=f'alerts.rules.RULES[{key!r}]',
                id='alerts.E001',
            ))
        if not spec.is_status:
            if not has_extract:
                errors.append(Error(
                    f'Metric rule {key!r} has no extractor',
                    hint='Provide extract(snapshot) -> [(subject, value)]',
                    obj=f'alerts.rules.RULES[{key!r}]',
                    id='alerts.E001',
                ))
            if spec.threshold is None:
                errors.append(Error(
                    f'Metric rule {key!r} has no threshold definition',
                    hint='Define Threshold(default, min, max, unit, clear_margin)',
                    obj=f'alerts.rules.RULES[{key!r}]',
                    id='alerts.E001',
                ))
            else:
                t = spec.threshold
                if not (t.min < t.default <= t.max):
                    errors.append(Error(
                        f'Alert rule {key!r} threshold default {t.default} is outside '
                        f'({t.min}, {t.max}]',
                        hint='Default must be greater than min and at most max',
                        obj=f'alerts.rules.RULES[{key!r}].threshold',
                        id='alerts.E001',
                    ))
                if not (0 <= t.clear_margin < t.default):
                    errors.append(Error(
                        f'Alert rule {key!r} clear_margin {t.clear_margin} must be '
                        f'>= 0 and below default {t.default}',
                        hint='clear_margin is subtracted from the threshold to stop flapping',
                        obj=f'alerts.rules.RULES[{key!r}].threshold',
                        id='alerts.E001',
                    ))

    return errors


@register('alerts')
def check_no_timeseries_source(app_configs, **kwargs):
    """Forbid timeseries model references in the alerting sources (alerts.E002)."""
    errors = []
    app_dir = Path(__file__).resolve().parent

    for relative in SCANNED_SOURCES:
        path = app_dir / relative
        if not path.exists():
            continue
        source = path.read_text(encoding='utf-8', errors='replace')
        for token in FORBIDDEN_SOURCE_TOKENS:
            if token in source:
                errors.append(Error(
                    f'{relative} references {token} — check_alerts must read '
                    f'LatestSnapshot only',
                    hint=(
                        'Alert rules read Rig and LatestSnapshot; add a separate '
                        'aggregator if a rule needs history'
                    ),
                    obj=str(path),
                    id='alerts.E002',
                ))

    return errors