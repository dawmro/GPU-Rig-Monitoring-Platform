"""Defense test: LOGGING file-handler fallback (E101).

Bug class: logging.config.dictConfig() instantiates every handler declared in
LOGGING['handlers'], even one no logger references. Declaring the 'file'
handler unconditionally and merely detaching it from root['handlers'] still
opens logs/app.log at django.setup(), so every manage.py command died with
"ValueError: Unable to configure handler 'file'" when app.log was not writable
by the running user (e.g. created root:root by root gunicorn / root cron).

Checks:
  1. settings.LOGGING declares no orphan handler and no missing handler,
     and the declared 'file' handler (when present) targets a writable file.
  2. The 'file' handler is declared iff logs/app.log is writable right now.
  3. E101 fires for an orphan 'file' handler and for a declared-but-unwritable
     file handler (negative tests against a patched settings.LOGGING).
  4. Functional: with app.log chmod 000, a fresh Python process that calls
     django.setup() succeeds, logs to console only, and omits the 'file'
     handler from LOGGING['handlers']. (Skipped when running as root, where
     chmod 000 does not block writes.)

Standalone script (no DB access needed):
    python3 tests/test_logging_file_fallback.py
"""
import json
import os
import stat
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _paths import GPU_MONITOR_DIR  # noqa: E402

sys.path.insert(0, str(GPU_MONITOR_DIR))
os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'gpu_monitor.settings')

import django  # noqa: E402
django.setup()

from django.conf import settings  # noqa: E402
from metrics_app import checks as metrics_checks  # noqa: E402

LOG_FILE = GPU_MONITOR_DIR / 'logs' / 'app.log'


def _e101(errors):
    return [e for e in errors if e.id == 'metrics_app.E101']


def main():
    logging_cfg = settings.LOGGING
    handlers = logging_cfg['handlers']
    root_handlers = logging_cfg['root']['handlers']

    # 1. No orphan / missing handlers; current check passes
    assert not _e101(metrics_checks.check_logging_handlers_reachable(None)), (
        'E101 fired in the current environment: %s'
        % [e.msg for e in _e101(metrics_checks.check_logging_handlers_reachable(None))]
    )
    assert 'console' in handlers and 'console' in root_handlers
    print('ok 1: LOGGING declares only attached handlers (E101 clean)')

    # 2. The file handler is declared iff app.log is writable right now
    writable = os.access(str(LOG_FILE), os.W_OK)
    assert ('file' in handlers) == writable, (
        f"'file' handler presence ({'file' in handlers}) != writable ({writable})"
    )
    if writable:
        assert 'file' in root_handlers
        assert handlers['file']['filename'] == str(LOG_FILE)
        assert handlers['file']['class'] == 'logging.handlers.RotatingFileHandler'
    else:
        assert 'file' not in root_handlers
    print(f'ok 2: file handler declared iff app.log writable (writable={writable})')

    # 3. Negative tests for E101
    original_logging = settings.LOGGING
    try:
        # 3a. orphan handler: declared but detached from root (the original bug)
        orphan = {
            'version': 1,
            'handlers': {
                'console': {'class': 'logging.StreamHandler'},
                'file': {'class': 'logging.handlers.RotatingFileHandler',
                         'filename': str(LOG_FILE)},
            },
            'root': {'handlers': ['console']},
        }
        settings.LOGGING = orphan
        errs = _e101(metrics_checks.check_logging_handlers_reachable(None))
        assert len(errs) == 1, [(e.id, e.msg) for e in errs]
        assert "handler 'file'" in errs[0].msg, errs[0].msg

        # 3b. referenced handler that is not declared
        missing = {
            'version': 1,
            'handlers': {'console': {'class': 'logging.StreamHandler'}},
            'root': {'handlers': ['console', 'file']},
        }
        settings.LOGGING = missing
        errs = _e101(metrics_checks.check_logging_handlers_reachable(None))
        assert any("not declared" in e.msg for e in errs), [e.msg for e in errs]

        # 3c. declared file handler whose file is not writable
        unwritable_cfg = {
            'version': 1,
            'handlers': {
                'console': {'class': 'logging.StreamHandler'},
                'file': {'class': 'logging.handlers.RotatingFileHandler',
                         'filename': str(LOG_FILE)},
            },
            'root': {'handlers': ['file', 'console']},
        }
        settings.LOGGING = unwritable_cfg
        old_mode = stat.S_IMODE(os.stat(LOG_FILE).st_mode)
        os.chmod(LOG_FILE, 0o444)
        try:
            errs = _e101(metrics_checks.check_logging_handlers_reachable(None))
            assert any('not writable' in e.msg for e in errs), [e.msg for e in errs]
        finally:
            os.chmod(LOG_FILE, old_mode)
        print('ok 3: E101 catches orphan handler, missing handler, unwritable file handler')
    finally:
        settings.LOGGING = original_logging
        metrics_checks.check_logging_handlers_reachable(None)

    # 4. Functional fallback: app.log unwritable -> django.setup() still works
    if os.geteuid() == 0:
        print('ok 4: skipped functional fallback (root can always write app.log)')
    else:
        old_mode = stat.S_IMODE(os.stat(LOG_FILE).st_mode)
        try:
            os.chmod(LOG_FILE, 0o000)
            env = dict(os.environ)
            env['DJANGO_SETTINGS_MODULE'] = 'gpu_monitor.settings'
            env.pop('DJANGO_SETTINGS_MODULE_OVERRIDE', None)
            code = (
                'import os, sys, json, logging\n'
                f'sys.path.insert(0, {str(GPU_MONITOR_DIR)!r})\n'
                'import django\n'
                'django.setup()\n'
                'from django.conf import settings\n'
                'root = logging.getLogger()\n'
                'print("RESULT=" + json.dumps({\n'
                '    "handlers": sorted(settings.LOGGING["handlers"].keys()),\n'
                '    "root_handlers": settings.LOGGING["root"]["handlers"],\n'
                '    "live": [type(h).__name__ for h in root.handlers],\n'
                '}))\n'
            )
            proc = subprocess.run(
                [sys.executable, '-c', code], cwd=str(GPU_MONITOR_DIR), env=env,
                capture_output=True, text=True, timeout=60,
            )
            assert proc.returncode == 0, (
                f'manage.py-equivalent django.setup() failed with app.log unreadable:\n'
                f'{proc.stderr[-1500:]}'
            )
            line = [ln for ln in proc.stdout.splitlines() if ln.startswith('RESULT=')]
            assert line, f'no RESULT line in output: {proc.stdout!r}'
            result = json.loads(line[-1][len('RESULT='):])
            assert result['handlers'] == ['console'], result
            assert result['root_handlers'] == ['console'], result
            assert result['live'] == ['StreamHandler'], result
            print('ok 4: app.log chmod 000 -> django.setup() OK, console-only, no file handler declared')
        finally:
            os.chmod(LOG_FILE, old_mode)

    print('LOGGING_FALLBACK_DEFENSE_OK')


if __name__ == '__main__':
    main()