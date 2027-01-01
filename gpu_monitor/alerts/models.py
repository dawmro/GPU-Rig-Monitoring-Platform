from django.conf import settings
from django.db import models


class AlertRule(models.Model):
    """One user's choice for one catalog rule (enabled flag + threshold).

    Rows exist only for rules the user has saved from the Profile page. A rule with
    no row falls back to the catalog default in alerts/rules.py, so adding a rule
    later does not rewrite saved choices.
    """

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name='alert_rules',
    )
    rule_key = models.CharField(max_length=64)
    is_enabled = models.BooleanField(default=False)
    threshold = models.FloatField(null=True, blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'alerts_alertrule'
        unique_together = [('user', 'rule_key')]

    def __str__(self):
        return f'{self.rule_key} for user {self.user_id} ({"on" if self.is_enabled else "off"})'


class AlertState(models.Model):
    """Current alert state for one subject (rig, GPU, disk).

    The row is keyed per subject so a hot GPU 0 cannot mask GPU 1, and a full disk
    cannot mask another disk. Rig-level rules use subject ''. Thresholds are not
    stored here — a changed threshold is picked up on the next evaluation.
    """

    class State(models.TextChoices):
        OK = 'ok', 'OK'
        PENDING = 'pending', 'Pending'
        FIRING = 'firing', 'Firing'

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name='alert_states',
    )
    rule_key = models.CharField(max_length=64, db_index=True)
    rig = models.ForeignKey(
        'rigs.Rig',
        on_delete=models.CASCADE,
        related_name='alert_states',
    )
    subject = models.CharField(max_length=64, blank=True, default='')  # '', 'gpu:0', 'disk:/dev/sda'
    state = models.CharField(max_length=10, choices=State.choices, default=State.OK, db_index=True)
    breach_since = models.DateTimeField(null=True, blank=True)
    fired_at = models.DateTimeField(null=True, blank=True)
    resolved_at = models.DateTimeField(null=True, blank=True)
    last_value = models.FloatField(null=True, blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'alerts_alertstate'
        constraints = [
            models.UniqueConstraint(
                fields=['user', 'rule_key', 'rig', 'subject'],
                name='uniq_alert_state',
            ),
        ]
        indexes = [
            models.Index(fields=['user', 'state']),
        ]

    def __str__(self):
        return f'{self.rule_key} {self.rig_id} [{self.subject}] -> {self.state}'


class AlertEvent(models.Model):
    """One transition: the email outbox and the history log.

    `delivered=False` means the mail has not gone out yet (fresh transition or a
    failed send) and the next check run retries it. `suppressed` is reserved for
    maintenance-mode suppression (FUTURE_FEATURES §6); it is never emailed.
    """

    class EventType(models.TextChoices):
        TRIGGERED = 'triggered', 'Triggered'
        RECOVERED = 'recovered', 'Recovered'
        SUPPRESSED = 'suppressed', 'Suppressed'

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name='alert_events',
    )
    rule_key = models.CharField(max_length=64)
    rig = models.ForeignKey(
        'rigs.Rig',
        on_delete=models.CASCADE,
        related_name='alert_events',
    )
    subject = models.CharField(max_length=64, blank=True, default='')
    event_type = models.CharField(max_length=12, choices=EventType.choices)
    value = models.FloatField(null=True, blank=True)
    message = models.TextField(blank=True, default='')  # plain-English audit text, not localised
    delivered = models.BooleanField(default=False)
    attempts = models.PositiveSmallIntegerField(default=0)
    error = models.CharField(max_length=500, blank=True, default='')
    # Dashboard bell: null = not yet seen in the UI. Set by the Clear action;
    # rows are never deleted, the table stays the audit/outbox log.
    seen_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        db_table = 'alerts_alertevent'
        indexes = [
            models.Index(fields=['user', 'delivered']),
            models.Index(fields=['user', 'seen_at']),
            models.Index(fields=['rig', '-created_at']),
        ]

    def __str__(self):
        return f'{self.event_type} {self.rule_key} {self.rig_id} [{self.subject}] delivered={self.delivered}'