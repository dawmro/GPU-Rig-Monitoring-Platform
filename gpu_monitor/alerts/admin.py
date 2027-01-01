from django.contrib import admin

from .models import AlertEvent, AlertRule, AlertState


@admin.register(AlertRule)
class AlertRuleAdmin(admin.ModelAdmin):
    list_display = ('user', 'rule_key', 'is_enabled', 'threshold', 'updated_at')
    list_filter = ('rule_key', 'is_enabled')
    search_fields = ('user__email',)
    readonly_fields = ('updated_at',)


@admin.register(AlertState)
class AlertStateAdmin(admin.ModelAdmin):
    list_display = ('user', 'rule_key', 'rig', 'subject', 'state', 'last_value',
                    'breach_since', 'fired_at', 'resolved_at')
    list_filter = ('rule_key', 'state')
    search_fields = ('user__email',)
    readonly_fields = ('updated_at',)


@admin.register(AlertEvent)
class AlertEventAdmin(admin.ModelAdmin):
    list_display = ('created_at', 'user', 'event_type', 'rule_key', 'rig', 'subject',
                    'value', 'delivered', 'attempts')
    list_filter = ('event_type', 'delivered', 'rule_key')
    search_fields = ('user__email', 'message')
    readonly_fields = ('created_at',)