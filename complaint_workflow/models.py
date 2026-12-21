from django.conf import settings
from django.db import models


class CaseWorkflow(models.Model):
    control = models.OneToOneField('core.ComplaintCaseControl', primary_key=True, on_delete=models.CASCADE,
        related_name='workflow', db_comment='Native complaint governed by verified closure.')
    version = models.PositiveSmallIntegerField(default=2, db_comment='Version two requires reporting-team verification.')
    repeat_of = models.ForeignKey('core.ComplaintCaseControl', null=True, on_delete=models.SET_NULL,
        related_name='recurrences', db_comment='Explicit prior closed issue for this customer.')
    routing_branch = models.ForeignKey('core.OperationalLocation', null=True, on_delete=models.PROTECT,
        related_name='+', db_comment='Escalation branch when customer branch is unavailable.')
    actioned_at = models.DateTimeField(null=True, db_comment='Most recent receiving-team fix. Earlier attempts remain in case history.')

    class Meta:
        db_table = 'complaints_case_workflow'
        db_table_comment = 'Native complaint policy and recurrence. Retained with the complaint. Final verification is the closure event.'


class BranchTeam(models.Model):
    id = models.BigAutoField(primary_key=True, db_comment='Stable team identity.')
    group = models.ForeignKey('core.GroupSheetConfiguration', on_delete=models.CASCADE,
        related_name='complaint_teams', db_comment='Owning Complaints group.')
    branch = models.ForeignKey('core.OperationalLocation', on_delete=models.PROTECT,
        related_name='complaint_teams', db_comment='Responsible branch, independent of access grants.')
    manager = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL,
        related_name='complaint_teams_managed', db_comment='Primary escalation manager, revalidated on delivery.')
    officers = models.ManyToManyField(settings.AUTH_USER_MODEL, related_name='complaint_teams')
    revision = models.PositiveIntegerField(default=0, db_comment='Concurrency guard for roster edits.')

    class Meta:
        db_table = 'complaints_branch_team'
        db_table_comment = 'IT-maintained escalation routing. Membership confers no access.'
        constraints = [models.UniqueConstraint(fields=['group', 'branch'], name='complaints_one_branch_team')]


class ReminderPolicy(models.Model):
    group = models.OneToOneField('core.GroupSheetConfiguration', primary_key=True, on_delete=models.CASCADE,
        related_name='complaint_reminder_policy', db_comment='Complaints group owning this IT policy.')
    channels = models.JSONField(db_comment='Enabled reminder channels. An absent policy means group Telegram only.')

    class Meta:
        db_table = 'complaints_reminder_policy'
        db_table_comment = 'Authoritative IT channel choices until group deletion.'


class WhatsAppConsent(models.Model):
    id = models.BigAutoField(primary_key=True, db_comment='Staff consent identity.')
    group = models.ForeignKey('core.GroupSheetConfiguration', on_delete=models.CASCADE,
        related_name='complaint_whatsapp_consents', db_comment='Group where the staff member opted in.')
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE,
        related_name='complaint_whatsapp_consents', db_comment='Staff member recording their own choice.')
    phone_digest = models.CharField(max_length=64, db_comment='Keyed fingerprint invalidating consent on number change.')
    granted_at = models.DateTimeField(auto_now=True, db_comment='Most recent explicit opt-in time.')

    class Meta:
        db_table = 'complaints_whatsapp_consent'
        db_table_comment = 'Current voluntary WhatsApp consent, removed on withdrawal or staff or group deletion.'
        constraints = [models.UniqueConstraint(fields=['group', 'user'], name='complaints_staff_whatsapp_choice')]


class Reminder(models.Model):
    channel = models.CharField(max_length=12, default='group', db_comment='Transport. Historical receipts are Telegram group posts.')
    recipient = models.CharField(max_length=32, default='', blank=True, db_comment='Staff account key for private alerts. Empty for group posts.')
    command = models.CharField(max_length=64, default='', blank=True,
        db_comment='IT send request fingerprint. Empty for scheduled deliveries.')
    id = models.BigAutoField(primary_key=True, db_comment='Delivery ledger identity.')
    workflow = models.ForeignKey(CaseWorkflow, on_delete=models.CASCADE, related_name='reminders',
        db_comment='Open complaint included in this group notification.')
    day = models.DateField(db_comment='Nairobi delivery day, shared by deadline and digest.')
    state = models.CharField(max_length=16, db_comment='Sending, sent, retry, uncertain or failed.')
    attempts = models.PositiveIntegerField(default=1, db_comment='Provider dispatch attempts.')
    attempted_at = models.DateTimeField(db_comment='Last dispatch reservation time.')
    message_id = models.CharField(max_length=128, blank=True, db_comment='Provider acknowledgement when known.')

    class Meta:
        db_table = 'complaints_reminder_delivery'
        db_table_comment = 'Daily send reservations and receipts retained with native complaints.'
        constraints = [models.UniqueConstraint(fields=['workflow', 'day', 'channel', 'recipient', 'command'], name='complaints_destination_command')]


class HBDigest(models.Model):
    id = models.BigAutoField(primary_key=True, db_comment='Private HB summary delivery identity.')
    group = models.ForeignKey('core.GroupSheetConfiguration', on_delete=models.CASCADE, related_name='hb_digests',
        db_comment='Complaints group covered by the summary.')
    recipient = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='hb_complaint_digests',
        db_comment='HB staff member authorized at send time.')
    day = models.DateField(db_comment='Nairobi delivery date.')
    channel = models.CharField(max_length=8, db_comment='Private Telegram DM or email.')
    command = models.CharField(max_length=64, blank=True, default='', db_comment='IT command fingerprint, blank for cron.')
    state = models.CharField(max_length=16, db_comment='Sending, sent, retry, uncertain or failed.')
    attempts = models.PositiveSmallIntegerField(default=1, db_comment='Number of reservations for this delivery.')
    attempted_at = models.DateTimeField(db_comment='Latest reservation time.')
    message_ids = models.JSONField(default=list, db_comment='Provider receipts including Telegram continuation messages.')

    class Meta:
        db_table = 'complaints_hb_digest_delivery'
        db_table_comment = 'HB summary delivery history retained until recipient or group deletion.'
        constraints = [models.UniqueConstraint(fields=['group', 'day', 'recipient', 'channel', 'command'],
                                               name='complaints_hb_digest_once')]
