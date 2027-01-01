from django.conf import settings
from django.contrib.auth import get_user_model
from django.db import connection
from django.test import Client, TestCase
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from accounts.checks import check_language_sync_middleware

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