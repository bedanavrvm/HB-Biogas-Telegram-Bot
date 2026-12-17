from django.db import models


class PublicationState(models.Model):
    key = models.CharField(primary_key=True, max_length=96, db_comment='Quota scope, destination digest or scheduled runner key.')
    data = models.JSONField(default=dict, db_comment='Bounded counters, deadlines, alert state and reconciliation cursor. No cell contents.')
    updated_at = models.DateTimeField(auto_now=True, db_comment='Last change to this operational checkpoint.')

    class Meta:
        db_table = 'sheets_publication_state'
        db_table_comment = 'Derived publication pacing and health checkpoints. Replaced in place. No workflow or customer authority.'
