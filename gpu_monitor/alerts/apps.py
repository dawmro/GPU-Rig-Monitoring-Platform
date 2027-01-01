from django.apps import AppConfig


class AlertsConfig(AppConfig):
    default_auto_field = 'django.db.models.BigAutoField'
    name = 'alerts'
    verbose_name = 'Alerts'

    def ready(self):
        # Import checks at app-ready time, not at import time, so they run under
        # `manage.py check` / `manage.py test` (same pattern as dashboard/apps.py).
        from . import checks  # noqa: F401