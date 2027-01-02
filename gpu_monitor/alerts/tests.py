from datetime import timedelta
from io import StringIO
from types import SimpleNamespace
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core import mail
from django.core.mail import EmailMessage
from django.core.management import call_command
from django.db import connection
from django.test import SimpleTestCase, TestCase, override_settings
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from alerts import checks, rules
from alerts.models import AlertEvent, AlertRule, AlertState
from metrics_app.models import LatestSnapshot
from rigs.models import Rig

User = get_user_model()


class RuleCatalogTests(SimpleTestCase):
    def test_catalog_check_reports_no_errors(self):
        self.assertEqual(checks.check_rule_catalog(None), [])

    def test_sources_do_not_reference_timeseries_models(self):
        self.assertEqual(checks.check_no_timeseries_source(None), [])

    def test_expected_rule_keys(self):
        self.assertEqual(
            list(rules.RULES),
            ['rig_offline', 'rig_recovered', 'gpu_temp', 'gpu_fan', 'cpu_temp',
             'storage_usage', 'memory_usage', 'swap_usage'],
        )

    def test_status_rules_are_default_on_metric_rules_default_off(self):
        for key, spec in rules.RULES.items():
            if spec.is_status:
                self.assertTrue(spec.default_enabled, key)
            else:
                self.assertFalse(spec.default_enabled, key)

    def test_every_metric_rule_has_extractor_and_threshold(self):
        for key, spec in rules.RULES.items():
            if spec.is_status:
                self.assertIsNone(spec.extract, key)
                self.assertIsNone(spec.threshold, key)
            else:
                self.assertTrue(callable(spec.extract), key)
                self.assertIsNotNone(spec.threshold, key)

    def test_every_metric_rule_sustains_ten_minutes(self):
        for key, spec in rules.RULES.items():
            if not spec.is_status:
                self.assertEqual(spec.duration_s, 600, key)

    def test_threshold_defaults_inside_bounds(self):
        for key, spec in rules.RULES.items():
            if spec.threshold is None:
                continue
            t = spec.threshold
            self.assertLess(t.min, t.default, key)
            self.assertLessEqual(t.default, t.max, key)
            self.assertGreaterEqual(t.clear_margin, 0, key)
            self.assertLess(t.clear_margin, t.default, key)

    def test_groups_exist(self):
        group_keys = {key for key, _label in rules.GROUPS}
        for key, spec in rules.RULES.items():
            self.assertIn(spec.group, group_keys, key)


class RuleResolutionTests(SimpleTestCase):
    def test_enabled_defaults_without_row(self):
        spec = rules.RULES['gpu_temp']
        self.assertFalse(rules.effective_enabled(spec, None))
        self.assertTrue(rules.effective_enabled(rules.RULES['rig_offline'], None))

    def test_row_overrides_default(self):
        spec = rules.RULES['rig_offline']
        row = SimpleNamespace(is_enabled=False, threshold=None)
        self.assertFalse(rules.effective_enabled(spec, row))

    def test_threshold_uses_row_then_default(self):
        spec = rules.RULES['gpu_temp']
        self.assertEqual(rules.effective_threshold(spec, None), spec.threshold.default)
        row = SimpleNamespace(is_enabled=True, threshold=None)
        self.assertEqual(rules.effective_threshold(spec, row), spec.threshold.default)
        row = SimpleNamespace(is_enabled=True, threshold=91.5)
        self.assertEqual(rules.effective_threshold(spec, row), 91.5)


class ExtractorTests(SimpleTestCase):
    def _snapshot(self, **kwargs):
        defaults = dict(
            gpu_temps_json=[],
            gpu_fans_json=[],
            cpu_temp_c=None,
            storage_devices_json=[],
            storage_usage_pcts_json=[],
            mem_used_bytes=None,
            mem_total_bytes=None,
            swap_used_bytes=None,
            swap_total_bytes=None,
        )
        defaults.update(kwargs)
        return SimpleNamespace(**defaults)

    def test_gpu_temps_use_index_subjects_and_skip_none(self):
        snap = self._snapshot(gpu_temps_json=[72.0, None, 80.5])
        self.assertEqual(rules.RULES['gpu_temp'].extract(snap),
                         [('gpu:0', 72.0), ('gpu:2', 80.5)])

    def test_cpu_temp_missing_is_empty(self):
        self.assertEqual(rules.RULES['cpu_temp'].extract(self._snapshot()), [])
        self.assertEqual(rules.RULES['cpu_temp'].extract(self._snapshot(cpu_temp_c=61.0)),
                         [('', 61.0)])

    def test_storage_pairs_devices_with_percentages(self):
        snap = self._snapshot(
            storage_devices_json=['/dev/sda', '/dev/nvme0n1'],
            storage_usage_pcts_json=[93.0, None],
        )
        self.assertEqual(rules.RULES['storage_usage'].extract(snap),
                         [('disk:/dev/sda', 93.0)])

    def test_gpu_fans_use_index_subjects_and_skip_none(self):
        snap = self._snapshot(gpu_fans_json=[60.0, None, 92.0])
        self.assertEqual(rules.RULES['gpu_fan'].extract(snap),
                         [('gpu:0', 60.0), ('gpu:2', 92.0)])

    def test_gpu_fans_missing_is_empty(self):
        self.assertEqual(rules.RULES['gpu_fan'].extract(self._snapshot()), [])

    def test_swap_percentage_derived_and_skips_unknown_total(self):
        snap = self._snapshot(swap_used_bytes=7, swap_total_bytes=10)
        self.assertEqual(rules.RULES['swap_usage'].extract(snap), [('', 70.0)])
        snap = self._snapshot(swap_used_bytes=7, swap_total_bytes=0)
        self.assertEqual(rules.RULES['swap_usage'].extract(snap), [])
        snap = self._snapshot()
        self.assertEqual(rules.RULES['swap_usage'].extract(snap), [])

    def test_memory_percentage_derived_and_skips_unknown_total(self):
        snap = self._snapshot(mem_used_bytes=7, mem_total_bytes=10)
        self.assertEqual(rules.RULES['memory_usage'].extract(snap), [('', 70.0)])
        snap = self._snapshot(mem_used_bytes=7, mem_total_bytes=0)
        self.assertEqual(rules.RULES['memory_usage'].extract(snap), [])
        snap = self._snapshot()
        self.assertEqual(rules.RULES['memory_usage'].extract(snap), [])


class SubjectTests(SimpleTestCase):
    def test_split_subject(self):
        self.assertEqual(rules.split_subject(''), (None, ''))
        self.assertEqual(rules.split_subject('gpu:0'), ('gpu', '0'))
        self.assertEqual(rules.split_subject('disk:/dev/sda'), ('disk', '/dev/sda'))


@override_settings(
    EMAIL_BACKEND='django.core.mail.backends.locmem.EmailBackend',
    SITE_URL='https://rigs.example.test',
)
class CheckAlertsCommandTests(TestCase):
    """End-to-end evaluation of check_alerts."""

    def setUp(self):
        self.user = User.objects.create_user(
            username='owner@example.com', email='owner@example.com', password='test-password-1234'
        )
        self.rig = Rig.objects.create(owner=self.user, name='rig-a',
                                       status=Rig.Status.ONLINE)

    def _snapshot(self, rig=None, **fields):
        defaults = dict(
            gpu_temps_json=[],
            cpu_temp_c=None,
            storage_devices_json=[],
            storage_usage_pcts_json=[],
            mem_used_bytes=None,
            mem_total_bytes=None,
        )
        defaults.update(fields)
        snapshot, _created = LatestSnapshot.objects.update_or_create(
            rig_uuid=(rig or self.rig).uuid,
            defaults={'timestamp': timezone.now(), **defaults},
        )
        return snapshot

    def _set_rule(self, user, key, enabled=True, threshold=None):
        AlertRule.objects.update_or_create(
            user=user, rule_key=key,
            defaults={'is_enabled': enabled, 'threshold': threshold},
        )

    def _run(self, *args):
        call_command('check_alerts', *args, stdout=StringIO())

    def _age_breach(self, rule_key, seconds):
        for state in AlertState.objects.filter(rule_key=rule_key):
            state.breach_since = timezone.now() - timedelta(seconds=seconds)
            state.save(update_fields=['breach_since'])

    # ── threshold rules ──────────────────────────────────────────────────

    def test_gpu_temp_pending_then_fires_after_duration(self):
        self._snapshot(gpu_temps_json=[90.0])
        self._set_rule(self.user, 'gpu_temp')

        self._run()
        state = AlertState.objects.get(rule_key='gpu_temp')
        self.assertEqual(state.state, AlertState.State.PENDING)
        self.assertEqual(len(mail.outbox), 0)

        self._age_breach('gpu_temp', 601)
        self._run()
        state.refresh_from_db()
        self.assertEqual(state.state, AlertState.State.FIRING)
        self.assertEqual(len(mail.outbox), 1)

    def test_hysteresis_keeps_firing_then_recovery_mail(self):
        self._snapshot(gpu_temps_json=[90.0])
        self._set_rule(self.user, 'gpu_temp')
        self._run()
        self._age_breach('gpu_temp', 601)
        self._run()
        self.assertEqual(len(mail.outbox), 1)

        # 82 is below the 85 trigger but above the 85-5 clear threshold.
        self._snapshot(gpu_temps_json=[82.0])
        self._run()
        state = AlertState.objects.get(rule_key='gpu_temp')
        self.assertEqual(state.state, AlertState.State.FIRING)
        self.assertEqual(len(mail.outbox), 1)

        self._snapshot(gpu_temps_json=[79.0])
        self._run()
        state.refresh_from_db()
        self.assertEqual(state.state, AlertState.State.OK)
        self.assertEqual(len(mail.outbox), 2)
        self.assertIn('Cleared', mail.outbox[1].body)

    def test_storage_usage_requires_sustained_ten_minutes(self):
        self._snapshot(storage_devices_json=['/dev/sda'],
                       storage_usage_pcts_json=[95.0])
        self._set_rule(self.user, 'storage_usage')

        self._run()
        state = AlertState.objects.get(rule_key='storage_usage')
        self.assertEqual(state.state, AlertState.State.PENDING)
        self.assertEqual(state.subject, 'disk:/dev/sda')
        self.assertEqual(len(mail.outbox), 0)

        self._age_breach('storage_usage', 601)
        self._run()
        state.refresh_from_db()
        self.assertEqual(state.state, AlertState.State.FIRING)
        self.assertEqual(len(mail.outbox), 1)

    def test_two_hot_gpus_produce_one_email_two_events(self):
        self._snapshot(gpu_temps_json=[95.0, 96.0])
        self._set_rule(self.user, 'gpu_temp')
        self._run()
        self._age_breach('gpu_temp', 601)
        self._run()

        self.assertEqual(AlertState.objects.filter(rule_key='gpu_temp').count(), 2)
        self.assertEqual(AlertEvent.objects.filter(rule_key='gpu_temp').count(), 2)
        self.assertEqual(len(mail.outbox), 1)
        self.assertIn('GPU 0', mail.outbox[0].body)
        self.assertIn('GPU 1', mail.outbox[0].body)

    def test_vanished_gpu_resolves_silently(self):
        self._snapshot(storage_devices_json=['/dev/sda', '/dev/sdb'],
                       storage_usage_pcts_json=[95.0, 95.0])
        self._set_rule(self.user, 'storage_usage')
        self._run()
        self._age_breach('storage_usage', 601)
        self._run()
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(AlertState.objects.filter(state=AlertState.State.FIRING).count(), 2)

        self._snapshot(storage_devices_json=['/dev/sda'],
                       storage_usage_pcts_json=[95.0])
        self._run()

        gone = AlertState.objects.get(subject='disk:/dev/sdb')
        self.assertEqual(gone.state, AlertState.State.OK)
        self.assertIsNotNone(gone.resolved_at)
        self.assertEqual(len(mail.outbox), 1)  # no recovery mail for removed hardware

    def test_gpu_fan_fires_above_threshold_after_duration(self):
        self._snapshot(gpu_fans_json=[80.0, 95.0])
        self._set_rule(self.user, 'gpu_fan')

        self._run()
        state = AlertState.objects.get(rule_key='gpu_fan', subject='gpu:0')
        self.assertEqual(state.state, AlertState.State.PENDING)
        self.assertEqual(AlertState.objects.get(rule_key='gpu_fan', subject='gpu:1')
                         .state, AlertState.State.PENDING)
        self.assertEqual(len(mail.outbox), 0)

        self._age_breach('gpu_fan', 601)
        self._run()
        state.refresh_from_db()
        self.assertEqual(state.state, AlertState.State.FIRING)
        self.assertEqual(AlertState.objects.filter(rule_key='gpu_fan',
                                                   state=AlertState.State.FIRING).count(), 2)
        self.assertEqual(len(mail.outbox), 1)
        self.assertIn('GPU fan', mail.outbox[0].body)
        self.assertIn('GPU 0', mail.outbox[0].body)

    def test_gpu_fan_below_threshold_never_fires(self):
        self._snapshot(gpu_fans_json=[79.0])
        self._set_rule(self.user, 'gpu_fan')

        self._run()
        self._age_breach('gpu_fan', 601)
        self._run()
        self.assertEqual(AlertState.objects.filter(rule_key='gpu_fan').count(), 0)
        self.assertEqual(len(mail.outbox), 0)

    def test_gpu_fan_missing_fan_values_are_skipped(self):
        self._snapshot(gpu_fans_json=[None, 95.0])
        self._set_rule(self.user, 'gpu_fan')

        self._run()

        self.assertEqual(
            list(AlertState.objects.filter(rule_key='gpu_fan').values_list('subject', flat=True)),
            ['gpu:1'],
        )

    def test_swap_usage_fires_after_duration_and_skips_rig_without_swap(self):
        self._snapshot(swap_used_bytes=8, swap_total_bytes=10)
        self._set_rule(self.user, 'swap_usage')

        self._run()
        state = AlertState.objects.get(rule_key='swap_usage')
        self.assertEqual(state.state, AlertState.State.PENDING)

        self._age_breach('swap_usage', 601)
        self._run()
        state.refresh_from_db()
        self.assertEqual(state.state, AlertState.State.FIRING)
        self.assertEqual(len(mail.outbox), 1)
        self.assertIn('Swap usage', mail.outbox[0].body)

    def test_swap_usage_no_swap_rig_never_fires(self):
        self._snapshot(swap_used_bytes=0, swap_total_bytes=0)
        self._set_rule(self.user, 'swap_usage')

        self._run()
        self._age_breach('swap_usage', 601)
        self._run()

        self.assertEqual(AlertState.objects.filter(rule_key='swap_usage').count(), 0)
        self.assertEqual(len(mail.outbox), 0)

    # ── status rules ─────────────────────────────────────────────────────

    def test_online_stale_online_round_trip_sends_nothing(self):
        self.rig.status = Rig.Status.STALE
        self.rig.save(update_fields=['status'])
        self._run()

        self.assertEqual(len(mail.outbox), 0)
        self.assertEqual(AlertState.objects.count(), 0)

    def test_offline_alerts_once_then_recovery(self):
        self.rig.status = Rig.Status.OFFLINE
        self.rig.save(update_fields=['status'])

        self._run()
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(AlertEvent.objects.get().event_type, AlertEvent.EventType.TRIGGERED)

        self._run()
        self.assertEqual(len(mail.outbox), 1)  # no repeat while still offline

        self.rig.status = Rig.Status.ONLINE
        self.rig.save(update_fields=['status'])
        self._run()
        self.assertEqual(len(mail.outbox), 2)
        self.assertIn('Rig back online', mail.outbox[1].body)
        self.assertNotIn('Cleared', mail.outbox[1].body)
        self.assertIn('Rig back online', mail.outbox[1].subject)
        # The first (trigger) mail says Rig offline, not "Rig offline: Alert".
        self.assertIn('Rig offline', mail.outbox[0].body)
        self.assertNotIn(': Alert', mail.outbox[0].body)

    def test_recovery_disabled_still_fires_offline_but_no_recovery_mail(self):
        self._set_rule(self.user, 'rig_offline', True)
        self._set_rule(self.user, 'rig_recovered', False)
        self.rig.status = Rig.Status.OFFLINE
        self.rig.save(update_fields=['status'])

        self._run()
        self.assertEqual(len(mail.outbox), 1)
        self.rig.status = Rig.Status.ONLINE
        self.rig.save(update_fields=['status'])
        self._run()
        self.assertEqual(len(mail.outbox), 1)

    # ── outbox / failure handling ────────────────────────────────────────

    def test_bad_recipient_does_not_stop_other_users(self):
        other = User.objects.create_user(
            username='other@example.com', email='other@example.com', password='test-password-1234'
        )
        Rig.objects.create(owner=other, name='rig-b', status=Rig.Status.OFFLINE)
        self.rig.status = Rig.Status.OFFLINE
        self.rig.save(update_fields=['status'])
        original_send = EmailMessage.send

        def fake_send(message, fail_silently=False):
            if message.to == ['owner@example.com']:
                raise ValueError('bad recipient')
            return original_send(message, fail_silently=fail_silently)

        with patch.object(EmailMessage, 'send', fake_send):
            self._run()

        failed = AlertEvent.objects.get(user=self.user)
        self.assertFalse(failed.delivered)
        self.assertEqual(failed.attempts, 1)
        self.assertIn('bad recipient', failed.error)
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(mail.outbox[0].to, [other.email])
        self.assertTrue(AlertEvent.objects.get(user=other).delivered)

    def test_failed_send_retries_next_run_without_duplicate(self):
        self.rig.status = Rig.Status.OFFLINE
        self.rig.save(update_fields=['status'])

        def failing_send(message, fail_silently=False):
            raise ValueError('smtp down')

        with patch.object(EmailMessage, 'send', failing_send):
            self._run()
        event = AlertEvent.objects.get()
        self.assertFalse(event.delivered)
        self.assertEqual(len(mail.outbox), 0)

        self._run()
        event.refresh_from_db()
        self.assertTrue(event.delivered)
        self.assertEqual(event.attempts, 2)
        self.assertEqual(len(mail.outbox), 1)

        self._run()
        self.assertEqual(len(mail.outbox), 1)

    def test_undelivered_trigger_cleared_before_send_sends_nothing(self):
        self._snapshot(gpu_temps_json=[95.0])
        self._set_rule(self.user, 'gpu_temp')
        self._run()
        self._age_breach('gpu_temp', 601)

        def failing_send(message, fail_silently=False):
            raise ValueError('smtp down')

        with patch.object(EmailMessage, 'send', failing_send):
            self._run()
        self.assertEqual(AlertEvent.objects.filter(delivered=False).count(), 1)

        # Clears before the trigger was ever delivered: no recovered mail either.
        self._snapshot(gpu_temps_json=[70.0])
        self._run()

        self.assertEqual(AlertEvent.objects.count(), 0)
        state = AlertState.objects.get(rule_key='gpu_temp')
        self.assertEqual(state.state, AlertState.State.OK)
        self.assertEqual(len(mail.outbox), 0)

    def test_dry_run_writes_nothing_and_sends_nothing(self):
        self.rig.status = Rig.Status.OFFLINE
        self.rig.save(update_fields=['status'])

        self._run('--dry-run')

        self.assertEqual(AlertState.objects.count(), 0)
        self.assertEqual(AlertEvent.objects.count(), 0)
        self.assertEqual(len(mail.outbox), 0)

    # ── scope / permissions ──────────────────────────────────────────────

    def test_admin_gets_no_copy_of_other_users_alerts(self):
        admin = User.objects.create_user(
            username='admin@example.com', email='admin@example.com',
            password='test-password-1234', is_admin=True, is_staff=True,
        )
        self.rig.status = Rig.Status.OFFLINE
        self.rig.save(update_fields=['status'])

        self._run()

        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(mail.outbox[0].to, [self.user.email])
        self.assertNotIn(admin.email, mail.outbox[0].to)

    def test_user_with_all_rules_disabled_is_not_evaluated(self):
        for key in rules.RULES:
            self._set_rule(self.user, key, False)
        self._snapshot(gpu_temps_json=[99.0])

        with CaptureQueriesContext(connection) as ctx:
            self._run()

        sql = ' '.join(quote['sql'] for quote in ctx)
        self.assertNotIn('metrics_latest_snapshot', sql)
        self.assertEqual(AlertState.objects.count(), 0)
        self.assertEqual(len(mail.outbox), 0)

    def test_command_reads_snapshot_only(self):
        self._snapshot(gpu_temps_json=[90.0])
        self._set_rule(self.user, 'gpu_temp')

        with CaptureQueriesContext(connection) as ctx:
            self._run()

        sql = ' '.join(quote['sql'] for quote in ctx)
        self.assertNotIn('metrics_metricsnapshot', sql)
        self.assertNotIn('metrics_gpumetric', sql)
        self.assertNotIn('metrics_storagemetric', sql)
        snapshot_queries = [q for q in ctx if 'metrics_latest_snapshot' in q['sql']]
        self.assertEqual(len(snapshot_queries), 1)

    # ── mail formatting / language ───────────────────────────────────────

    def test_mail_link_uses_site_url(self):
        self.rig.status = Rig.Status.OFFLINE
        self.rig.save(update_fields=['status'])

        self._run()

        self.assertIn(f'https://rigs.example.test/dashboard/rigs/{self.rig.uuid}/',
                      mail.outbox[0].body)

    def test_mail_omits_link_when_site_url_unset(self):
        self.rig.status = Rig.Status.OFFLINE
        self.rig.save(update_fields=['status'])

        with override_settings(SITE_URL=''):
            self._run()

        self.assertNotIn('Dashboard:', mail.outbox[0].body)
        self.assertNotIn('/dashboard/rigs/', mail.outbox[0].body)

    def test_batch_subject_summarizes_rigs(self):
        Rig.objects.create(owner=self.user, name='rig-b', status=Rig.Status.OFFLINE)
        self.rig.status = Rig.Status.OFFLINE
        self.rig.save(update_fields=['status'])

        self._run()

        self.assertEqual(len(mail.outbox), 1)
        self.assertIn('rig-a', mail.outbox[0].subject)
        self.assertIn('rig-b', mail.outbox[0].subject)

    def test_mail_uses_user_language(self):
        self.user.language = 'pl'
        self.user.save(update_fields=['language'])
        self.rig.status = Rig.Status.OFFLINE
        self.rig.save(update_fields=['status'])

        self._run()

        self.assertEqual(len(mail.outbox), 1)
        self.assertIn('Otrzymujesz tę wiadomość', mail.outbox[0].body)

    def test_blank_language_falls_back_to_english(self):
        self.rig.status = Rig.Status.OFFLINE
        self.rig.save(update_fields=['status'])

        self._run()

        self.assertIn('You receive this email', mail.outbox[0].body)


@override_settings(
    EMAIL_BACKEND='django.core.mail.backends.locmem.EmailBackend',
    SITE_URL='https://rigs.example.test',
)
class AlertBellTests(TestCase):
    """Dashboard bell: unseen AlertEvent rows, per-user, Clear marks seen."""

    def setUp(self):
        self.user = User.objects.create_user(
            username='bell@example.com', email='bell@example.com', password='test-password-1234'
        )
        self.rig = Rig.objects.create(owner=self.user, name='rig-a', status=Rig.Status.ONLINE)
        self.client.force_login(self.user)

    def _event(self, user=None, rig=None, rule_key='rig_offline', event_type='triggered',
               subject='', value=None, seen_at=None):
        return AlertEvent.objects.create(
            user=user or self.user,
            rig=rig or self.rig,
            rule_key=rule_key,
            subject=subject,
            event_type=event_type,
            value=value,
            message='test',
            delivered=True,
            seen_at=seen_at,
        )

    def test_bell_requires_login(self):
        from django.test import Client
        response = Client().get(reverse('alerts:bell'))
        self.assertEqual(response.status_code, 302)

    def test_badge_counts_only_own_unseen_events(self):
        self._event()
        self._event()
        self._event(seen_at=timezone.now())
        other = User.objects.create_user(
            username='other2@example.com', email='other2@example.com',
            password='test-password-1234',
        )
        other_rig = Rig.objects.create(owner=other, name='rig-b', status=Rig.Status.OFFLINE)
        self._event(user=other, rig=other_rig)

        response = self.client.get(reverse('alerts:bell-count'))

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context['unseen_count'], 2)
        self.assertContains(response, 'animate-pulse')
        self.assertContains(response, 'bg-red-600')

    def test_badge_not_flashing_when_nothing_unseen(self):
        response = self.client.get(reverse('alerts:bell-count'))

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context['unseen_count'], 0)
        self.assertNotContains(response, 'animate-pulse')
        self.assertNotContains(response, 'bg-red-600')

    def test_clear_marks_own_unseen_events_only(self):
        mine = self._event()
        mine_seen = self._event(seen_at=timezone.now())
        other = User.objects.create_user(
            username='other3@example.com', email='other3@example.com',
            password='test-password-1234',
        )
        other_rig = Rig.objects.create(owner=other, name='rig-b', status=Rig.Status.OFFLINE)
        theirs = self._event(user=other, rig=other_rig)

        response = self.client.post(reverse('alerts:clear'))

        self.assertEqual(response.status_code, 302)
        mine.refresh_from_db()
        theirs.refresh_from_db()
        self.assertIsNotNone(mine.seen_at)
        self.assertIsNone(theirs.seen_at)

        # Idempotent: second clear changes nothing and does not fail.
        response = self.client.post(reverse('alerts:clear'))
        self.assertEqual(response.status_code, 302)
        mine.refresh_from_db()
        self.assertIsNotNone(mine.seen_at)

    def test_clear_requires_post(self):
        response = self.client.get(reverse('alerts:clear'))
        self.assertEqual(response.status_code, 405)

    def test_bell_list_shows_rig_back_online_for_recovered_status(self):
        self._event(event_type='recovered')

        response = self.client.get(reverse('alerts:bell-list'))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Rig back online')
        self.assertContains(response, 'rig-a')

    def test_bell_list_excludes_other_users_events(self):
        other = User.objects.create_user(
            username='other4@example.com', email='other4@example.com',
            password='test-password-1234',
        )
        other_rig = Rig.objects.create(owner=other, name='rig-hidden', status=Rig.Status.OFFLINE)
        self._event(user=other, rig=other_rig)

        response = self.client.get(reverse('alerts:bell-list'))

        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, 'rig-hidden')
        self.assertContains(response, 'No new alerts.')

    def test_bell_list_truncates_and_says_so(self):
        for _ in range(21):
            self._event()

        response = self.client.get(reverse('alerts:bell-list'))

        self.assertEqual(response.context['unseen_count'], 21)
        self.assertEqual(len(response.context['events']), 20)
        self.assertTrue(response.context['has_more_events'])
        self.assertContains(response, 'Showing the newest alerts only.')

    def test_clear_htmx_returns_cleared_bell_partial(self):
        self._event()

        response = self.client.post(reverse('alerts:clear'), HTTP_HX_REQUEST='true')

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'No new alerts.')
        self.assertNotContains(response, 'animate-pulse')
        self.assertEqual(response.context['unseen_count'], 0)

    def test_bell_badge_poll_targets_itself(self):
        """Badge poll must opt out of the <details> hx-target inheritance.

        Without hx-target="this" the 60 s badge poll inherits
        hx-target="#alert-bell-list-..." from <details> and outerHTML-swaps the
        list div away (duplicate bell icon + htmx:targetError on open).
        """
        response = self.client.get(reverse('alerts:bell'), {'bell_id': 'alert-bell-desktop'})
        content = response.content.decode()
        badge_tag = content.split(
            'id="alert-bell-badge-alert-bell-desktop"', 1)[1].split('>', 1)[0]
        self.assertIn('hx-target="this"', badge_tag)
        self.assertIn('hx-swap="outerHTML"', badge_tag)
        # The list div the details toggle targets must exist in the same response.
        self.assertIn('id="alert-bell-list-alert-bell-desktop"', content)

    def test_bell_html_lists_events_and_clear_form(self):
        self._event()

        response = self.client.get(reverse('alerts:bell'))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Rig offline')
        self.assertContains(response, 'hx-post="/dashboard/alerts/clear/"')
        self.assertContains(response, 'hx-trigger="every 60s"')


class AlertHistoryTests(TestCase):
    """Per-user alert history page: own events only, filters, pagination."""

    def setUp(self):
        self.user = User.objects.create_user(
            username='hist@example.com', email='hist@example.com',
            password='test-password-1234',
        )
        self.rig = Rig.objects.create(owner=self.user, name='rig-a', status=Rig.Status.ONLINE)
        self.other_rig = Rig.objects.create(
            owner=self.user, name='rig-b', status=Rig.Status.ONLINE
        )
        self.client.force_login(self.user)

    def _event(self, **kwargs):
        defaults = dict(
            user=self.user, rig=self.rig, rule_key='gpu_temp', subject='gpu:0',
            event_type='triggered', value=90.0, message='test', delivered=True,
        )
        defaults.update(kwargs)
        return AlertEvent.objects.create(**defaults)

    def test_history_requires_login(self):
        from django.test import Client
        response = Client().get(reverse('alerts:history'))
        self.assertEqual(response.status_code, 302)

    def test_history_shows_only_own_events(self):
        self._event()
        other = User.objects.create_user(
            username='hist-other@example.com', email='hist-other@example.com',
            password='test-password-1234',
        )
        other_rig = Rig.objects.create(owner=other, name='rig-hidden', status=Rig.Status.ONLINE)
        self._event(user=other, rig=other_rig)

        response = self.client.get(reverse('alerts:history'))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'rig-a')
        self.assertNotContains(response, 'rig-hidden')

    def test_history_filters_by_rig_rule_type_and_seen(self):
        shown = self._event(seen_at=timezone.now())
        other = self._event(rig=self.other_rig, rule_key='cpu_temp',
                            event_type='recovered', subject='', value=60.0)
        unseen = self._event(rule_key='memory_usage', subject='', value=96.0)

        url = reverse('alerts:history')

        def pks(**params):
            return {e.pk for e in self.client.get(url, params).context['events']}

        self.assertEqual(pks(rig=str(self.rig.uuid)), {shown.pk, unseen.pk})
        self.assertEqual(pks(rule='cpu_temp'), {other.pk})
        self.assertEqual(pks(type='recovered'), {other.pk})
        self.assertEqual(pks(seen='unseen'), {other.pk, unseen.pk})
        self.assertEqual(pks(seen='seen'), {shown.pk})

    def test_invalid_filter_values_are_ignored(self):
        self._event()

        response = self.client.get(reverse('alerts:history'),
                                   {'rig': 'not-a-uuid', 'rule': 'nope', 'type': 'x',
                                    'seen': 'y'})

        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(response.context['rows']), 1)
        self.assertEqual(response.context['rig_filter'], '')
        self.assertEqual(response.context['rule_filter'], '')

    def test_history_paginates(self):
        for _ in range(51):
            self._event()

        response = self.client.get(reverse('alerts:history'))

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context['events'].paginator.count, 51)
        self.assertEqual(len(response.context['rows']), 50)
        self.assertTrue(response.context['events'].has_next())

        page_two = self.client.get(reverse('alerts:history'), {'page': 2})
        self.assertEqual(len(page_two.context['rows']), 1)

    def test_history_orders_newest_first(self):
        first = self._event()
        second = self._event()
        response = self.client.get(reverse('alerts:history'))
        self.assertEqual(list(response.context['events']), [second, first])

    def test_bell_list_links_to_history(self):
        self._event()
        response = self.client.get(reverse('alerts:bell-list'))
        self.assertContains(response, 'href="/dashboard/alerts/"')


class AlertEventCleanupTests(TestCase):
    """cleanup_alert_events: 90-day retention, dry-run, --days override."""

    def setUp(self):
        self.user = User.objects.create_user(
            username='cleanup@example.com', email='cleanup@example.com',
            password='test-password-1234',
        )
        self.rig = Rig.objects.create(owner=self.user, name='rig-a',
                                      status=Rig.Status.ONLINE)

    def _event(self, days_ago):
        event = AlertEvent.objects.create(
            user=self.user, rig=self.rig, rule_key='gpu_temp',
            event_type='triggered', message='test', delivered=True,
        )
        AlertEvent.objects.filter(pk=event.pk).update(
            created_at=timezone.now() - timedelta(days=days_ago))
        return event

    def test_default_retention_deletes_events_older_than_90_days(self):
        old = self._event(91)
        kept = self._event(89)

        call_command('cleanup_alert_events', stdout=StringIO())

        self.assertFalse(AlertEvent.objects.filter(pk=old.pk).exists())
        self.assertTrue(AlertEvent.objects.filter(pk=kept.pk).exists())

    def test_dry_run_does_not_delete(self):
        old = self._event(91)

        call_command('cleanup_alert_events', '--dry-run', stdout=StringIO())

        self.assertTrue(AlertEvent.objects.filter(pk=old.pk).exists())

    def test_days_option_overrides_retention(self):
        self._event(31)
        self._event(29)

        call_command('cleanup_alert_events', '--days=30', stdout=StringIO())

        self.assertEqual(AlertEvent.objects.count(), 1)
