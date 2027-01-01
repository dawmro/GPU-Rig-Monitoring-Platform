"""
Django settings for gpu_monitor project.
"""

import os
from pathlib import Path
from django.core.exceptions import ImproperlyConfigured

BASE_DIR = Path(__file__).resolve().parent.parent


def env_bool(name: str, default: bool = False) -> bool:
    value = os.environ.get(name)
    if value is None:
        return default
    return value.strip().lower() in ("true", "1", "yes", "on")


def env_list(name: str, default=None):
    if default is None:
        default = []
    value = os.environ.get(name, "")
    if not value.strip():
        return default
    return [item.strip() for item in value.split(",") if item.strip()]


SECRET_KEY = os.environ.get(
    "DJANGO_SECRET_KEY",
    "django-insecure-dgh%o#sc)en+d9xdisy2+v3mzs(+jyzsmyh5s_dp-f%dtb!1wo",
)

DEBUG = env_bool("DJANGO_DEBUG", True)

# Host header allowlist: hostnames/IPs only, comma-separated in .env
ALLOWED_HOSTS = env_list("DJANGO_ALLOWED_HOSTS", ["127.0.0.1", "localhost"])

INSTALLED_APPS = [
    'django.contrib.admin',
    'django.contrib.auth',
    'django.contrib.contenttypes',
    'django.contrib.sessions',
    'django.contrib.messages',
    'django.contrib.staticfiles',
    'django.contrib.humanize',
    'django_htmx',
    'rest_framework',
    'accounts',
    'rigs',
    'metrics_app',
    'dashboard',
    'audit',
    'alerts',
    'vast_ai.apps.VastAiConfig',
]

MIDDLEWARE = [
    'django.middleware.security.SecurityMiddleware',
    'django.contrib.sessions.middleware.SessionMiddleware',
    'django.middleware.locale.LocaleMiddleware',
    'django.middleware.common.CommonMiddleware',
    'django.middleware.csrf.CsrfViewMiddleware',
    'django.contrib.auth.middleware.AuthenticationMiddleware',
    # Persist the language cookie onto User.language (needs request.user, so it
    # sits after AuthenticationMiddleware). See accounts/middleware.py.
    'accounts.middleware.SyncUserLanguageMiddleware',
    'django.contrib.messages.middleware.MessageMiddleware',
    'django.middleware.clickjacking.XFrameOptionsMiddleware',
    'django_htmx.middleware.HtmxMiddleware',
    'audit.middleware.AuditMiddleware',
]

ROOT_URLCONF = 'gpu_monitor.urls'

TEMPLATES = [
    {
        'BACKEND': 'django.template.backends.django.DjangoTemplates',
        'DIRS': [BASE_DIR / 'templates'],
        'APP_DIRS': True,
        'OPTIONS': {
            'context_processors': [
                'django.template.context_processors.request',
                'django.contrib.auth.context_processors.auth',
                'django.contrib.messages.context_processors.messages',
            ],
        },
    },
]

WSGI_APPLICATION = 'gpu_monitor.wsgi.application'

DATABASES = {
    'default': {
        'ENGINE': 'django.db.backends.postgresql',
        'NAME': os.environ.get('DB_NAME', 'gpu_monitor'),
        'USER': os.environ.get('DB_USER', 'gpu_monitor'),
        'PASSWORD': os.environ.get('DB_PASSWORD', 'gpu_monitor'),
        'HOST': os.environ.get('DB_HOST', '127.0.0.1'),
        'PORT': os.environ.get('DB_PORT', '5432'),
    }
}

AUTH_PASSWORD_VALIDATORS = [
    {'NAME': 'django.contrib.auth.password_validation.UserAttributeSimilarityValidator'},
    {'NAME': 'django.contrib.auth.password_validation.MinimumLengthValidator'},
    {'NAME': 'django.contrib.auth.password_validation.CommonPasswordValidator'},
    {'NAME': 'django.contrib.auth.password_validation.NumericPasswordValidator'},
]

LANGUAGE_CODE = 'en'
LANGUAGES = [
    ('en', 'English'),
    ('pl', 'Polski'),
    ('de', 'Deutsch'),
    ('ru', 'Русский'),
]
LOCALE_PATHS = [BASE_DIR / 'locale']
LANGUAGE_COOKIE_AGE = 365 * 24 * 60 * 60
TIME_ZONE = 'UTC'
USE_I18N = True
USE_TZ = True

STATIC_URL = 'static/'
STATIC_ROOT = BASE_DIR / 'staticfiles'
STATICFILES_DIRS = [
    BASE_DIR / 'static',
]

DEFAULT_AUTO_FIELD = 'django.db.models.BigAutoField'

AUTH_USER_MODEL = 'accounts.User'

LOGIN_URL = '/accounts/login/'
LOGIN_REDIRECT_URL = '/dashboard/rigs/'
LOGOUT_REDIRECT_URL = '/accounts/login/'

REST_FRAMEWORK = {
    'DEFAULT_AUTHENTICATION_CLASSES': [],
    'DEFAULT_PERMISSION_CLASSES': [],
    'DEFAULT_THROTTLE_CLASSES': [
        'rest_framework.throttling.AnonRateThrottle',
    ],
    'DEFAULT_THROTTLE_RATES': {
        'anon': '10/min',
        'ingest': '2/min',
        'chart_data': '120/min',
    },
}

# ── Cache Configuration ───────────────────────────────────────────────────────
# LocMemCache with limits to prevent unbounded memory growth
CACHES = {
    'default': {
        'BACKEND': 'django.core.cache.backends.locmem.LocMemCache',
        'LOCATION': 'gpu-monitor-cache',
        'OPTIONS': {
            'MAX_ENTRIES': 10000,
            'CULL_FREQUENCY': 3,
        }
    }
}

# ── API Key Authentication ──────────────────────────────────────────────────────
# Generate once: python -c "import secrets; print(secrets.token_hex(32))"
# Store in environment/secrets manager — NOT in code
API_KEY_LOOKUP_SECRET = os.environ.get("API_KEY_LOOKUP_SECRET")
if not API_KEY_LOOKUP_SECRET:
    raise ImproperlyConfigured("API_KEY_LOOKUP_SECRET must be set in environment")

# Vast.ai API token encryption key (Fernet URL-safe base64 key).
# Generate with: python -c "import base64,secrets; print(base64.urlsafe_b64encode(secrets.token_bytes(32)).decode())"
# Empty string default allows Django to start without it; encryption operations will fail with a clear error.
VAST_AI_ENCRYPTION_KEY = os.environ.get("VAST_AI_ENCRYPTION_KEY", "")

# Security settings controlled from .env
# ALLOWED_HOSTS uses hostnames/IPs only
# CSRF_TRUSTED_ORIGINS uses full origins with scheme, e.g. https://example.com
CSRF_TRUSTED_ORIGINS = env_list("CSRF_TRUSTED_ORIGINS", [])

SECURE_SSL_REDIRECT = env_bool("SECURE_SSL_REDIRECT", not DEBUG)
SESSION_COOKIE_SECURE = env_bool("SESSION_COOKIE_SECURE", not DEBUG)
CSRF_COOKIE_SECURE = env_bool("CSRF_COOKIE_SECURE", not DEBUG)

SESSION_COOKIE_HTTPONLY = env_bool("SESSION_COOKIE_HTTPONLY", True)
SESSION_COOKIE_SAMESITE = os.environ.get("SESSION_COOKIE_SAMESITE", "Lax")
CSRF_COOKIE_SAMESITE = os.environ.get("CSRF_COOKIE_SAMESITE", "Lax")

# Because Django is behind Nginx and Nginx forwards X-Forwarded-Proto,
# Django needs this so request.is_secure() works correctly.
SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")

# Optional forwarded host/port support behind reverse proxies
USE_X_FORWARDED_HOST = env_bool("USE_X_FORWARDED_HOST", True)
USE_X_FORWARDED_PORT = env_bool("USE_X_FORWARDED_PORT", True)

SESSION_ENGINE = "django.contrib.sessions.backends.db"

# Optional extra browser security headers/settings
SECURE_CONTENT_TYPE_NOSNIFF = env_bool("SECURE_CONTENT_TYPE_NOSNIFF", True)
SECURE_BROWSER_XSS_FILTER = env_bool("SECURE_BROWSER_XSS_FILTER", True)
X_FRAME_OPTIONS = os.environ.get("X_FRAME_OPTIONS", "DENY")
SECURE_REFERRER_POLICY = os.environ.get("SECURE_REFERRER_POLICY", "same-origin")

SECURE_HSTS_SECONDS = int(os.environ.get("SECURE_HSTS_SECONDS", "0"))
SECURE_HSTS_INCLUDE_SUBDOMAINS = env_bool("SECURE_HSTS_INCLUDE_SUBDOMAINS", False)
SECURE_HSTS_PRELOAD = env_bool("SECURE_HSTS_PRELOAD", False)


# ── Email Configuration ──────────────────────────────────────────────────────
# Default: console backend (prints emails to terminal) — safe for development.
# For production with Gmail SMTP, set these environment variables:
#   EMAIL_HOST=smtp.gmail.com
#   EMAIL_PORT=587
#   EMAIL_USE_TLS=true
#   EMAIL_HOST_USER=youragent@gmail.com
#   EMAIL_HOST_PASSWORD=xxxx xxxx xxxx xxxx   (16-char app-specific password)
#   DEFAULT_FROM_EMAIL=noreply@yourdomain.com
#
# Gmail setup:
#   1. Enable 2-Factor Authentication on the Google account
#   2. Generate App Password: https://myaccount.google.com/apppasswords
#      Select app: "Mail", Select device: "Other (Custom name)" → "GPU Rig Monitor"
#      Copy the 16-character password (spaces are for display only)
#   3. Use that password as EMAIL_HOST_PASSWORD
#   4. Sending limit: ~500 emails/day for free Gmail accounts
#
# To switch from console to SMTP, set EMAIL_HOST — if EMAIL_HOST is empty,
# the console backend is used automatically.
_email_host = os.environ.get('EMAIL_HOST', '')
if _email_host:
    EMAIL_BACKEND = 'django.core.mail.backends.smtp.EmailBackend'
    EMAIL_HOST = _email_host
    EMAIL_PORT = int(os.environ.get('EMAIL_PORT', '587'))
    EMAIL_USE_TLS = os.environ.get('EMAIL_USE_TLS', 'true').lower() in ('true', '1', 'yes')
    EMAIL_HOST_USER = os.environ.get('EMAIL_HOST_USER', '')
    EMAIL_HOST_PASSWORD = os.environ.get('EMAIL_HOST_PASSWORD', '')
else:
    EMAIL_BACKEND = 'django.core.mail.backends.console.EmailBackend'
    EMAIL_HOST = 'localhost'
    EMAIL_PORT = 587
    EMAIL_USE_TLS = True
    EMAIL_HOST_USER = ''
    EMAIL_HOST_PASSWORD = ''

DEFAULT_FROM_EMAIL = os.environ.get('DEFAULT_FROM_EMAIL', 'noreply@gpurgmonitor.local')
SERVER_EMAIL = DEFAULT_FROM_EMAIL

# Base URL used to build absolute links in alert emails (rendered by a cron
# command with no request, so the host cannot come from the request). Empty
# means "omit the link" — never guess a host.
SITE_URL = os.environ.get('SITE_URL', '').rstrip('/')

# Only attach the file handler if logs/app.log is writable.
#
# IMPORTANT: logging.config.dictConfig() instantiates EVERY handler declared
# in LOGGING['handlers'], even one that no logger references. Declaring the
# 'file' handler unconditionally and only removing it from root['handlers']
# therefore still opens app.log at django.setup() and crashes with
# "Unable to configure handler 'file'" (ValueError <- PermissionError).
# The 'file' handler must not be in the handlers dict at all when the file
# cannot be written by this process.
_log_dir = BASE_DIR / 'logs'
_log_file = _log_dir / 'app.log'
_handlers = {
    'console': {
        'class': 'logging.StreamHandler',
        'formatter': 'json',
    },
}
_root_handlers = ['console']
try:
    _log_dir.mkdir(parents=True, exist_ok=True)
    # Probe: open for append (also creates app.log when missing).
    # Raises PermissionError/OSError if the directory or file is not writable.
    with open(str(_log_file), 'a'):
        pass
    _handlers['file'] = {
        'level': 'INFO',
        'class': 'logging.handlers.RotatingFileHandler',
        'filename': str(_log_file),
        'maxBytes': 10 * 1024 * 1024,
        'backupCount': 3,
        'formatter': 'json',
    }
    _root_handlers = ['file', 'console']
except OSError:
    pass  # Log directory/file not writable, use console only

LOGGING = {
    'version': 1,
    'disable_existing_loggers': False,
    'formatters': {
        'json': {
            'format': '{"ts":"%(asctime)s","level":"%(levelname)s","module":"%(name)s","msg":"%(message)s"}',
        },
    },
    # Only handlers that will actually be attached are declared here (E101)
    'handlers': _handlers,
    'root': {
        'handlers': _root_handlers,
        'level': 'INFO',
    },
}
