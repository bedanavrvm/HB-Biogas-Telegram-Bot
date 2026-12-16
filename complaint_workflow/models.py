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


class Reminder(models.Model):
    id = models.BigAutoField(primary_key=True, db_comment='Delivery ledger identity.')
    workflow = models.ForeignKey(CaseWorkflow, on_delete=models.CASCADE, related_name='reminders',
        db_comment='Open complaint included in this group notification.')
    day = models.DateField(db_comment='Nairobi delivery day, shared by deadline and digest.')
    state = models.CharField(max_length=16, db_comment='Sending, sent, retry, uncertain or failed.')
    attempts = models.PositiveIntegerField(default=1, db_comment='Telegram dispatch attempts.')
    attempted_at = models.DateTimeField(db_comment='Last dispatch reservation time.')
    message_id = models.CharField(max_length=64, blank=True, db_comment='Telegram acknowledgement when known.')

    class Meta:
        db_table = 'complaints_reminder_delivery'
        db_table_comment = 'Daily send reservations and receipts retained with native complaints.'
        constraints = [models.UniqueConstraint(fields=['workflow', 'day'], name='complaints_one_daily_reminder')]
