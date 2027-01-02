from django.conf import settings
from django.contrib.auth import get_user_model
from django.db import connection
from django.test import Client, TestCase
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from accounts.checks import check_language_sync_middleware
from alerts import rules as alert_rules
from alerts.models import AlertRule

User = get_user_model()


class SyncUserLanguageMiddlewareTests(TestCase):
    """Cookie -> User.language sync (alert mail language depends on it)."""

    def setUp(self):
        self.user = User.objects.create_user(
            username='lang@example.com',
            email='lang@example.com',
            password='test-password-1234',
        )

    def _login(self):
        self.client.force_login(self.user)

    def test_language_cookie_is_saved_to_user(self):
        self._login()
        self.client.cookies[settings.LANGUAGE_COOKIE_NAME] = 'pl'

        response = self.client.get(reverse('accounts:profile'))

        self.assertEqual(response.status_code, 200)
        self.user.refresh_from_db()
        self.assertEqual(self.user.language, 'pl')

    def test_unsupported_cookie_is_ignored(self):
        self._login()
        self.client.cookies[settings.LANGUAGE_COOKIE_NAME] = 'xx'

        self.client.get(reverse('accounts:profile'))

        self.user.refresh_from_db()
        self.assertEqual(self.user.language, '')

    def test_set_language_url_is_skipped_then_synced_on_next_request(self):
        self._login()
        # Cookie left over from a previous choice; posting a new language must not
        # write this stale value over the new one.
        self.client.cookies[settings.LANGUAGE_COOKIE_NAME] = 'pl'

        response = self.client.post(
            '/i18n/setlang/',
            {'language': 'de', 'next': reverse('accounts:profile')},
        )

        self.assertEqual(response.status_code, 302)
        self.user.refresh_from_db()
        self.assertEqual(self.user.language, '')

        # The following request sees the cookie set by set_language and syncs it.
        self.client.get(reverse('accounts:profile'))
        self.user.refresh_from_db()
        self.assertEqual(self.user.language, 'de')

    def test_no_cookie_uses_saved_language(self):
        self.user.language = 'ru'
        self.user.save(update_fields=['language'])
        self._login()

        response = self.client.get(reverse('accounts:profile'))

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.cookies[settings.LANGUAGE_COOKIE_NAME].value, 'ru')

    def test_anonymous_request_does_not_fail(self):
        response = Client().get(reverse('accounts:login'))

        self.assertEqual(response.status_code, 200)
        self.assertNotIn(settings.LANGUAGE_COOKIE_NAME, response.cookies)

    def test_no_write_when_cookie_already_matches(self):
        self.user.language = 'pl'
        self.user.save(update_fields=['language'])
        self._login()
        self.client.cookies[settings.LANGUAGE_COOKIE_NAME] = 'pl'

        with CaptureQueriesContext(connection) as ctx:
            self.client.get(reverse('accounts:profile'))

        updates = [q['sql'] for q in ctx
                   if 'UPDATE' in q['sql'] and 'accounts_user' in q['sql']]
        self.assertEqual(updates, [])
        self.user.refresh_from_db()
        self.assertEqual(self.user.language, 'pl')


class LanguageMiddlewareCheckTests(TestCase):
    def test_check_passes_with_middleware_configured(self):
        self.assertEqual(check_language_sync_middleware(None), [])

    def test_check_reports_missing_middleware(self):
        from django.test import override_settings

        middleware = [m for m in settings.MIDDLEWARE
                      if m != 'accounts.middleware.SyncUserLanguageMiddleware']
        with override_settings(MIDDLEWARE=middleware):
            errors = check_language_sync_middleware(None)
        self.assertEqual(len(errors), 1)
        self.assertEqual(errors[0].id, 'accounts.E008')

class ProfileAlertRulesTests(TestCase):
    """Profile form: explicit per-user selection stored in AlertRule rows."""

    def setUp(self):
        self.user = User.objects.create_user(
            username='rules@example.com',
            email='rules@example.com',
            password='test-password-1234',
        )
        self.client.force_login(self.user)

    def _post(self, data):
        payload = {'action': 'update_alert_rules'}
        payload.update(data)
        return self.client.post(reverse('accounts:profile'), payload)

    def test_profile_renders_rule_catalog_with_defaults(self):
        response = self.client.get(reverse('accounts:profile'))
        content = response.content.decode()

        self.assertContains(response, 'Alert Notifications')
        self.assertContains(response, 'name="rule_gpu_temp_threshold"')
        # Status rules default ON, metric rules default OFF.
        self.assertIn('checked', _input_tag(content, 'rule_rig_offline_enabled'))
        self.assertNotIn('checked', _input_tag(content, 'rule_gpu_temp_enabled'))

    def test_profile_explains_trigger_clear_and_rearm_rules(self):
        response = self.client.get(reverse('accounts:profile'))

        self.assertContains(response, 'How alerts work')
        self.assertContains(response, 'Email is sent once when a rule triggers')
        self.assertContains(response, 'does not re-arm the alert')
        self.assertContains(response, 'There is no manual re-arm button')
        self.assertContains(response, 'below 80 °C for an 85 °C rule')

    def test_profile_alert_explanation_is_fully_translated_in_polish(self):
        """The whole "How alerts work" box must translate, not just some items."""
        self.client.cookies[settings.LANGUAGE_COOKIE_NAME] = 'pl'

        response = self.client.get(reverse('accounts:profile'))
        content = response.content.decode()

        # Every blocktranslate item of the explanation box, in Polish.
        self.assertIn('Reguły metryczne wyzwalają się', content)
        self.assertIn('na 10 minut', content)
        self.assertIn('Nowe zdarzenia pojawiają się też w dzwonku alertów', content)
        self.assertIn('Nie ma przycisku ręcznego ponownego uzbrojenia', content)
        self.assertIn('Dopóki warunek pozostaje powyżej progu', content)
        # No untranslated leftovers from the explanation box.
        self.assertNotIn('Email is sent once when a rule triggers', content)
        self.assertNotIn('There is no manual re-arm button', content)

    def test_save_enables_rule_and_stores_threshold(self):
        response = self._post({'rule_gpu_temp_enabled': 'on',
                               'rule_gpu_temp_threshold': '90'})

        self.assertEqual(response.status_code, 200)
        rows = {row.rule_key: row for row in AlertRule.objects.filter(user=self.user)}
        self.assertEqual(len(rows), len(alert_rules.RULES))
        self.assertTrue(rows['gpu_temp'].is_enabled)
        self.assertEqual(rows['gpu_temp'].threshold, 90.0)
        # Unchecked status rule is stored as an explicit False, threshold null.
        self.assertFalse(rows['rig_offline'].is_enabled)
        self.assertIsNone(rows['rig_offline'].threshold)

    def test_unchecking_everything_stores_all_disabled(self):
        self._post({'rule_rig_offline_enabled': 'on'})
        self._post({})

        rows = AlertRule.objects.filter(user=self.user)
        self.assertEqual(rows.count(), len(alert_rules.RULES))
        self.assertFalse(rows.filter(is_enabled=True).exists())

    def test_out_of_range_threshold_rejects_whole_save(self):
        response = self._post({
            'rule_rig_offline_enabled': 'on',
            'rule_gpu_temp_enabled': 'on',
            'rule_gpu_temp_threshold': '500',
        })

        self.assertEqual(response.status_code, 200)
        # Nothing was written, not even the valid rig_offline selection.
        self.assertFalse(AlertRule.objects.filter(user=self.user).exists())
        self.assertContains(response, 'must be between')

    def test_non_numeric_threshold_rejected(self):
        response = self._post({'rule_gpu_temp_enabled': 'on',
                               'rule_gpu_temp_threshold': 'hot'})

        self.assertEqual(response.status_code, 200)
        self.assertFalse(AlertRule.objects.filter(user=self.user).exists())
        self.assertContains(response, 'must be a number')

    def test_empty_threshold_uses_catalog_default(self):
        self._post({'rule_gpu_temp_enabled': 'on', 'rule_gpu_temp_threshold': ''})

        row = AlertRule.objects.get(user=self.user, rule_key='gpu_temp')
        self.assertEqual(row.threshold, 85.0)


def _input_tag(content, name):
    marker = f'name="{name}"'
    start = content.rfind('<input', 0, content.index(marker))
    end = content.index('>', content.index(marker))
    return content[start:end] + '>'
