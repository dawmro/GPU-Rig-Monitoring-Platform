"""i18n/localization tests.

Covers the infrastructure layer of the i18n plan that does not need a
database: settings, middleware order, locale catalog loading, the
language-switch endpoint and per-language cache isolation.
"""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path
from unittest.mock import patch

from django.conf import settings
from django.http import HttpResponse
from django.test import RequestFactory, SimpleTestCase
from django.utils import translation
from django.utils.translation import gettext


class I18nSettingsTests(SimpleTestCase):
    def test_languages_configured(self):
        codes = [code for code, _ in settings.LANGUAGES]
        self.assertEqual(codes, ['en', 'pl', 'de', 'ru'])

    def test_locale_paths_set(self):
        self.assertTrue(settings.LOCALE_PATHS)
        self.assertTrue(str(settings.LOCALE_PATHS[0]).endswith('/locale'))

    def test_locale_middleware_order(self):
        mw = settings.MIDDLEWARE
        self.assertIn('django.middleware.locale.LocaleMiddleware', mw)
        i = mw.index('django.middleware.locale.LocaleMiddleware')
        self.assertLess(mw.index('django.contrib.sessions.middleware.SessionMiddleware'), i)
        self.assertLess(i, mw.index('django.middleware.common.CommonMiddleware'))


class LanguageSwitchTests(SimpleTestCase):
    def test_set_language_sets_cookie_and_redirects(self):
        resp = self.client.post(
            '/i18n/setlang/',
            {'language': 'de', 'next': '/somewhere/'},
        )
        self.assertEqual(resp.status_code, 302)
        self.assertEqual(resp['Location'], '/somewhere/')
        self.assertEqual(resp.cookies['django_language'].value, 'de')
        self.assertEqual(resp.cookies['django_language']['max-age'], 365 * 24 * 3600)

    def test_unknown_language_falls_back(self):
        resp = self.client.post('/i18n/setlang/', {'language': 'xx', 'next': '/'})
        self.assertEqual(resp.status_code, 302)
        # Unknown code: Django drops it rather than persisting a bogus cookie.
        cookie = resp.cookies.get('django_language')
        self.assertTrue(cookie is None or cookie.value == 'en')

    def test_catalog_is_loaded(self):
        """A translated string from the pl catalog must come back translated."""
        with translation.override('pl'):
            self.assertEqual(gettext('Fleet'), 'Flota')


class CacheLanguageIsolationTests(SimpleTestCase):
    """Report cache keys and invalidation must cover every language."""

    def test_report_cache_key_includes_language(self):
        from django.core.cache.backends.locmem import LocMemCache
        from dashboard import views as dv

        for lang in ('en', 'pl', 'de', 'ru'):
            store = LocMemCache(f'test_{lang}', {})
            req = RequestFactory().get('/dashboard/rigs/u1/htmx-report/')
            req.user = type('U', (), {'id': 1, 'is_authenticated': True,
                                      'is_superuser': False,
                                      'electricity_rate_kwh': 0.2})()
            rig = type('R', (), {'uuid': 'u1', 'owner_id': 1, 'owner': req.user})()
            with translation.override(lang), \
                 patch.object(dv, '_get_rig_light_cached', return_value=rig), \
                 patch.object(dv, '_build_report_context',
                              return_value={'rows': [], 'power_total_kwh': 1.0}), \
                 patch.object(dv, 'render', return_value=HttpResponse('ok')), \
                 patch.object(dv, 'cache', store):
                dv.htmx_report_data(req, uuid='u1')
            self.assertIsNotNone(store.get(f'report_u1_24_{lang}'),
                                 f'report_u1_24_{lang} was not cached')

    def test_invalidation_targets_all_languages(self):
        from metrics_app import serializers as ser
        with patch.object(ser.cache, 'delete_many') as dm:
            ser.invalidate_report_caches('u1')
        called = set()
        for call in dm.call_args_list:
            called.update(call.args[0])
        expected = {f'report_u1_{h}_{lang}'
                    for h in (24, 168, 720)
                    for lang, _ in settings.LANGUAGES}
        self.assertTrue(expected.issubset(called))


class I18nCatalogCoverageTests(SimpleTestCase):
    """Guard: every translatable string in code must exist in the TSV catalog."""

    def test_no_missing_msgids(self):
        root = Path(settings.BASE_DIR).parent
        script = root / "scripts" / "i18n_audit_coverage.py"
        result = subprocess.run(
            [sys.executable, str(script)],
            cwd=str(root), capture_output=True, text=True, timeout=120,
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_js_catalog_serves_translations(self):
        from django.test import RequestFactory
        from django.views.i18n import JavaScriptCatalog

        request = RequestFactory().get("/jsi18n/")
        request.user = type("U", (), {"is_authenticated": False, "id": 0})()
        for lang, expected in (("pl", "Wczytano"), ("de", "Geladen"), ("ru", "\\u0417")):
            with translation.override(lang):
                body = JavaScriptCatalog().get(request).content.decode()
            self.assertIn(expected, body, f"{lang}: JS catalog missing translation")

    def test_all_templates_compile(self):
        """Every template in every app template dir must parse (catches tag errors)."""
        from django.template.loader import get_template

        root = Path(settings.BASE_DIR)
        names = []
        for f in root.rglob("*.html"):
            parts = f.relative_to(root).parts
            if "templates" not in parts:
                continue
            names.append("/".join(parts[parts.index("templates") + 1:]))
        self.assertTrue(names)
        for name in sorted(names):
            with self.subTest(template=name):
                get_template(name)
