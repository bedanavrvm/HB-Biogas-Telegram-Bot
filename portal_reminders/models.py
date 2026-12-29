from django.conf import settings
from django.db import models


class Preference(models.Model):
    user = models.OneToOneField(settings.AUTH_USER_MODEL, primary_key=True, related_name='portal_alerts',
        on_delete=models.CASCADE, db_comment='Staff member choosing Portal reminder channels.')
    channels = models.JSONField(default=list, db_comment='Allowed private channels within enabled Portal routes.')
    consent = models.CharField(max_length=64, blank=True, db_comment='Keyed fingerprint of the opted-in WhatsApp number.')
    updated_at = models.DateTimeField(auto_now=True, db_comment='Last change of private channel preferences.')

    class Meta:
        db_table = 'portal_reminder_preference'
        db_table_comment = 'Personal Portal notification choices, independent of workflow grants.'


class Delivery(models.Model):
    id = models.BigAutoField(primary_key=True, db_comment='Portal reminder reservation identity.')
    group = models.ForeignKey('core.GroupSheetConfiguration', on_delete=models.PROTECT, related_name='portal_deliveries',
        db_comment='Portal configuration owning the delivery.')
    key = models.CharField(max_length=64, unique=True, db_comment='Daily or manual destination, case and stage fingerprint.')
    reference = models.CharField(max_length=64, db_comment='Operational case reference without customer identity.')
    stage = models.CharField(max_length=32, db_comment='Pending responsibility at dispatch.')
    channel = models.CharField(max_length=12, db_comment='Selected provider channel.')
    recipient = models.CharField(max_length=32, blank=True, db_comment='Staff account key or blank for group delivery.')
    actor = models.CharField(max_length=32, blank=True, db_comment='Requesting IT account key or blank for cron.')
    state = models.CharField(max_length=16, default='sending', db_comment='Sending, accepted, failed or uncertain.')
    created_at = models.DateTimeField(auto_now_add=True, db_comment='Time reserved before contacting provider.')
    receipt = models.CharField(max_length=160, blank=True, db_comment='Provider message identifier if acknowledged.')

    class Meta:
        db_table = 'portal_reminder_delivery'
        db_table_comment = 'Unique Portal reminder reservations with redacted delivery outcomes.'
