"""Daily plans and latest reports; case transitions remain Portal-owned."""
import uuid

from django.conf import settings
from django.db import models
from django.utils import timezone


class Fca(models.Model):
    """Authoritative daily officer plan with a replaceable generated report."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False, db_comment='Stable FCA identity, independent of finance numbering.')
    visit_date = models.DateField(db_comment='Planned Nairobi date, never evidence that a visit happened.')
    creator = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name='created_portal_fcas', db_comment='Original officer; membership does not grant case access.')
    participants = models.ManyToManyField(settings.AUTH_USER_MODEL, through='FcaParticipant', related_name='participating_portal_fcas')
    rows = models.JSONField(default=list, db_comment='Validated appraisal references and collection-only facts with captured group, branch and product scope.')
    report = models.JSONField(default=dict, db_comment='Only the latest generated report payload; derived visit results never own workflow state.')
    revision = models.PositiveIntegerField(default=1, db_comment='Optimistic edit revision, including report regeneration.')
    completed_at = models.DateTimeField(null=True, blank=True, db_comment='Explicit officer completion time; date-based closure alone never fills this field.')
    completed_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT, related_name='completed_portal_fcas', db_comment='Authenticated officer who finalized this FCA; no case visit or approval is implied.')
    created_at = models.DateTimeField(auto_now_add=True, db_comment='Plan creation time in UTC.')
    updated_at = models.DateTimeField(auto_now=True, db_comment='Latest plan/report change time in UTC.')

    class Meta:
        db_table = 'portal_fca_plan_root'
        db_table_comment = 'Authoritative Portal daily FCA plan and latest derived report; retained until separately reviewed administrative deletion; no automatic purge.'
        ordering = ['-visit_date', '-created_at']

    @property
    def reference(self):
        return f'FCA-{self.number_record.number:06d}'

    @property
    def status(self):
        today = timezone.localdate()
        if self.completed_at or self.visit_date < today:
            return 'closed'
        return 'ongoing' if self.visit_date == today else 'planned'


class FcaNumber(models.Model):
    """Stable short references allocated by the database, independent of finance."""

    number = models.BigAutoField(primary_key=True, db_comment='Permanent short FCA number allocated by the native database sequence; never manually reset.')
    fca = models.OneToOneField(Fca, on_delete=models.CASCADE, related_name='number_record', db_comment='Owning UUID plan; a number never supplies workflow access.')

    class Meta:
        db_table = 'portal_fca_number_claim'
        db_table_comment = 'Authoritative short FCA number assignment for the plan lifetime; no automatic purge, reset or number recycling.'


class FcaParticipant(models.Model):
    """Named participating officer; current Portal authority is always rechecked."""

    id = models.BigAutoField(primary_key=True, db_comment='Internal officer membership identity.')
    fca = models.ForeignKey(Fca, on_delete=models.CASCADE, related_name='officer_memberships', db_comment='Owning daily FCA; removed only with that plan.')
    officer = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name='portal_fca_memberships', db_comment='Officer identity, not a new access grant.')

    class Meta:
        db_table = 'portal_fca_officer_membership'
        db_table_comment = 'Authoritative FCA officer membership for the plan lifetime; no workflow authority or independent purge.'
        constraints = [models.UniqueConstraint(fields=['fca', 'officer'], name='portal_fca_officer_unique')]
