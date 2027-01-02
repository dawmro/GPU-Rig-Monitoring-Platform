"""Defense test: alerting pipeline (rule catalog -> state -> mail).

Guards the failure classes the alerting feature can hit silently:
  1. Catalog rule misconfigured (missing extractor/threshold/bounds) -> fires nothing.
  2. check_alerts reaching into the timeseries tables from a 60 s cron.
  3. State tables / unique key / migration missing.
  4. Profile selection action or mail templates missing.
  5. SITE_URL setting dropped (mail links silently disappear).
  6. rig_delete forgetting to clean alert rows.

Standalone script (Django setup, no DB writes):
    DB_PASSWORD=... DJANGO_ALLOWED_HOSTS='*' python3 tests/test_alerting_defense.py
"""
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _paths import GPU_MONITOR_DIR  # noqa: E402

sys.path.insert(0, str(GPU_MONITOR_DIR))
os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'gpu_monitor.settings')

import django  # noqa: E402
django.setup()

from django.conf import settings  # noqa: E402
from django.template.loader import get_template  # noqa: E402

from alerts import checks as alert_checks  # noqa: E402
from alerts import rules  # noqa: E402
from alerts.management.commands import check_alerts  # noqa: E402
from alerts.models import AlertEvent, AlertRule, AlertState  # noqa: E402

PROJECT_ROOT = Path(GPU_MONITOR_DIR).parent
EXPECTED_RULES = (
    'rig_offline', 'rig_recovered', 'gpu_temp', 'gpu_fan', 'cpu_temp',
    'storage_usage', 'memory_usage', 'swap_usage',
)
FORBIDDEN_TOKENS = ('MetricSnapshot', 'GPUMetric', 'StorageMetric')


def main():
    # 1. Catalog: keys, extractor/status split, bounds
    assert tuple(rules.RULES) == EXPECTED_RULES, (
        f'catalog keys changed: {tuple(rules.RULES)}'
    )
    for key, spec in rules.RULES.items():
        if spec.is_status:
            assert spec.extract is None and spec.threshold is None, key
        else:
            assert callable(spec.extract), f'{key} has no extractor'
            assert spec.threshold is not None, f'{key} has no threshold'
            t = spec.threshold
            assert t.min < t.default <= t.max, f'{key} threshold bounds'
            assert 0 <= t.clear_margin < t.default, f'{key} clear margin'
            assert spec.duration_s >= 0, f'{key} duration'
    print('ok 1: eight catalog rules with extractor/status split and valid bounds')

    # 2. System checks: catalog valid, no timeseries source references
    assert alert_checks.check_rule_catalog(None) == [], 'alerts.E001 reported errors'
    assert alert_checks.check_no_timeseries_source(None) == [], 'alerts.E002 reported errors'
    print('ok 2: alerts.E001/E002 report no errors')

    # 3. State / event / rule models and the per-subject unique key
    rule_fields = {f.name for f in AlertRule._meta.get_fields()}
    assert {'user', 'rule_key', 'is_enabled', 'threshold'} <= rule_fields
    state_fields = {f.name for f in AlertState._meta.get_fields()}
    assert {'user', 'rule_key', 'rig', 'subject', 'state', 'breach_since',
            'fired_at', 'resolved_at', 'last_value'} <= state_fields
    event_fields = {f.name for f in AlertEvent._meta.get_fields()}
    assert {'user', 'rule_key', 'rig', 'subject', 'event_type', 'value',
            'delivered', 'attempts', 'error', 'message'} <= event_fields
    constraint_names = {c.name for c in AlertState._meta.constraints}
    assert 'uniq_alert_state' in constraint_names, 'AlertState unique key missing'
    assert AlertState._meta.db_table == 'alerts_alertstate'
    assert AlertEvent._meta.db_table == 'alerts_alertevent'
    assert AlertRule._meta.db_table == 'alerts_alertrule'
    migration = (Path(GPU_MONITOR_DIR) / 'alerts' / 'migrations' / '0001_initial.py')
    assert migration.exists(), 'alerts migration missing'
    print('ok 3: AlertRule/AlertState/AlertEvent models, unique key and migration present')

    # 4. Command stays on Rig + LatestSnapshot; one snapshot query per user
    import inspect
    source = inspect.getsource(check_alerts)
    for token in FORBIDDEN_TOKENS:
        assert token not in source, (
            f'check_alerts references {token} — must read LatestSnapshot only'
        )
    assert 'LatestSnapshot.objects.filter(rig_uuid__in=rig_uuids)' in source, (
        'command no longer loads snapshots in one query per user'
    )
    assert 'if not enabled:' in source, (
        'users with no enabled rules must be skipped before rig/snapshot queries'
    )
    print('ok 4: check_alerts reads snapshots only and skips disabled users')

    # 5. Templates exist and the command renders them
    for template_name in ('alerts/alert_email.txt', 'alerts/alert_email_subject.txt'):
        get_template(template_name)
    assert 'alerts/alert_email.txt' in source
    assert 'alerts/alert_email_subject.txt' in source
    assert 'override(language)' in source, 'mail language override missing'
    assert 'except Exception' in source, 'send failure must be caught per recipient'
    print('ok 5: mail templates load; language override and per-recipient try/except present')

    # 6. SITE_URL setting exists (empty default allowed, link omitted)
    assert hasattr(settings, 'SITE_URL'), 'settings.SITE_URL missing'
    print('ok 6: settings.SITE_URL present')

    # 7. Profile selection action + section
    views_source = (Path(GPU_MONITOR_DIR) / 'accounts' / 'views.py').read_text()
    assert 'update_alert_rules' in views_source
    assert 'AlertRule.objects.update_or_create' in views_source
    profile_template = (Path(GPU_MONITOR_DIR) / 'templates' / 'accounts' /
                        'profile.html').read_text()
    assert 'alert_rule_sections' in profile_template
    assert 'rule_{{ rule.spec.key }}_threshold' in profile_template
    print('ok 7: profile alert-rules action and form fields present')

    # 8. rig_delete cleans alert rows explicitly
    dashboard_source = (Path(GPU_MONITOR_DIR) / 'dashboard' / 'views.py').read_text()
    assert 'AlertState.objects.filter(rig_id=uuid).delete()' in dashboard_source
    assert 'AlertEvent.objects.filter(rig_id=uuid).delete()' in dashboard_source
    print('ok 8: rig_delete removes AlertState/AlertEvent')

    # 9. Catalog strings are in the i18n translation memory
    tsv = (PROJECT_ROOT / 'i18n' / 'ui_strings.tsv').read_text(encoding='utf-8')
    for key, spec in rules.RULES.items():
        assert spec.label in tsv, f'{key} label missing from ui_strings.tsv'
        assert spec.description in tsv, f'{key} description missing from ui_strings.tsv'
    print('ok 9: rule labels and descriptions present in i18n/ui_strings.tsv')

    # 10. Deploy sync copies every app (2027-01-01 ModuleNotFoundError: alerts.models)
    from types import SimpleNamespace
    from unittest.mock import patch

    from django.apps import apps as django_apps
    from django.test import override_settings
    from dashboard.checks import check_sync_script_covers_apps

    base_dir = Path(settings.BASE_DIR).resolve()
    discovered = []
    for config in django_apps.get_app_configs():
        app_path = Path(config.path).resolve()
        if app_path.parent != base_dir:
            continue
        assert (app_path / 'apps.py').is_file(), f'{config.label} has no apps.py'
        discovered.append(config.label)
    assert 'alerts' in discovered, 'alerts app not in local installed apps'
    blocking = [e for e in check_sync_script_covers_apps(None) if e.id == 'dashboard.E004']
    assert not blocking, 'dashboard.E004: ' + '; '.join(e.msg for e in blocking)
    sync_script = (PROJECT_ROOT / 'scripts' / 'sync_to_opt.sh').read_text()
    assert 'apps.py' in sync_script and 'APPS+=' in sync_script, (
        'sync_to_opt.sh must auto-discover apps with apps.py (not a hardcoded list)'
    )

    # Deployed tree shape: venv sits under BASE_DIR and must not be mistaken for a
    # project app (this was a real false positive: django_htmx has no apps.py).
    import tempfile
    with tempfile.TemporaryDirectory() as tmp:
        opt = Path(tmp) / 'gpu_monitor'
        local_app = opt / 'alerts'
        local_app.mkdir(parents=True)
        (local_app / 'apps.py').write_text('')
        venv_app = opt / 'venv' / 'lib' / 'python3.12' / 'site-packages' / 'django_htmx'
        venv_app.mkdir(parents=True)
        broken_app = opt / 'broken'
        broken_app.mkdir()
        configs = [
            SimpleNamespace(label='alerts', path=str(local_app)),
            SimpleNamespace(label='django_htmx', path=str(venv_app)),
            SimpleNamespace(label='broken', path=str(broken_app)),
        ]
        with override_settings(BASE_DIR=opt), \
                patch('dashboard.checks.apps.get_app_configs', return_value=configs):
            errors = [e for e in check_sync_script_covers_apps(None)
                      if e.id == 'dashboard.E004' and 'apps.py' in e.msg]
        messages = ' '.join(e.msg for e in errors)
        assert 'django_htmx' not in messages, 'venv app wrongly flagged as project app'
        assert 'broken' in messages, 'local app without apps.py must be flagged'
    print('ok 10: sync_to_opt.sh auto-discovers all apps (incl. alerts); E004 ignores venv apps')

    # 11. Dashboard alert bell (unseen events + Clear)
    from django.urls import reverse
    state_fields_all = {f.name for f in AlertEvent._meta.get_fields()}
    assert 'seen_at' in state_fields_all, 'AlertEvent.seen_at missing (bell needs it)'
    assert reverse('alerts:bell') == '/dashboard/alerts/bell/'
    assert reverse('alerts:clear') == '/dashboard/alerts/clear/'
    for tpl in ('alerts/_alert_bell.html', 'alerts/_alert_bell_badge.html',
                'alerts/_alert_bell_list.html'):
        get_template(tpl)
    base_html = (Path(GPU_MONITOR_DIR) / 'templates' / 'base.html').read_text()
    assert "{% url 'alerts:bell' %}" in base_html, 'base.html does not load the bell'
    views_src = (Path(GPU_MONITOR_DIR) / 'alerts' / 'views.py').read_text()
    assert '@require_POST' in views_src and 'seen_at=timezone.now()' in views_src, (
        'clear endpoint must be POST-only and set seen_at'
    )
    assert 'AlertEvent.objects.filter(user=user, seen_at__isnull=True)' in views_src, (
        'bell must scope unseen events to the requesting user'
    )
    print('ok 11: bell templates, urls, base.html include and per-user Clear wired')

    # 12. Alert history page (per-user read-only view of the outbox)
    assert reverse('alerts:history') == '/dashboard/alerts/'
    get_template('alerts/history.html')
    views_src = (Path(GPU_MONITOR_DIR) / 'alerts' / 'views.py').read_text()
    assert 'AlertEvent.objects.filter(user=request.user)' in views_src, (
        'history page must scope events to the requesting user'
    )
    assert 'Paginator' in views_src, 'history page must paginate'
    bell_list = (Path(GPU_MONITOR_DIR) / 'templates' / 'alerts' /
                 '_alert_bell_list.html').read_text()
    assert "{% url 'alerts:history' %}" in bell_list, 'bell is missing the View all link'
    print('ok 12: alert history page wired per-user with pagination and bell View all link')

    # 13. AlertEvent retention: 90-day cleanup command, guarded, wired into cron script
    from alerts.management.commands import cleanup_alert_events
    parser = cleanup_alert_events.Command().create_parser(
        'manage.py', 'cleanup_alert_events')
    assert parser.parse_args([]).days == 90, (
        'cleanup_alert_events default --days must be 90'
    )
    cleanup_src = inspect.getsource(cleanup_alert_events)
    assert 'except Exception' in cleanup_src, (
        'cleanup_alert_events must catch exceptions per run'
    )
    assert 'COUNT(*) FROM alerts_alertevent' in cleanup_src
    assert 'DELETE FROM alerts_alertevent' in cleanup_src
    retention = (Path(GPU_MONITOR_DIR) / 'deploy' / 'data_retention.sh').read_text()
    assert 'cleanup_alert_events --days=90' in retention, (
        'data_retention.sh must call cleanup_alert_events --days=90'
    )
    print('ok 13: cleanup_alert_events default 90 days, try/except, wired into data_retention.sh')

    # 14. Bell badge poll opts out of <details> hx-target inheritance
    badge_src = (Path(GPU_MONITOR_DIR) / 'templates' / 'alerts' /
                 '_alert_bell_badge.html').read_text()
    assert 'hx-target="this"' in badge_src, (
        'bell badge poll needs hx-target="this": otherwise it inherits the '
        '<details> hx-target and outerHTML-swaps the alert list away'
    )
    print('ok 14: bell badge poll sets hx-target="this"')

    print('\nAll alerting defense checks passed.')


if __name__ == '__main__':
    main()