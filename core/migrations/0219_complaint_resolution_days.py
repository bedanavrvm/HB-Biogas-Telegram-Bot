from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [('core', '0218_portal_officer_review_permissions')]
    operations = [
        migrations.AddField(
            model_name='groupsheetconfiguration', name='complaint_resolution_days',
            field=models.PositiveSmallIntegerField(
                default=5, db_comment='Completed days allowed for future Complaints Mini App cases.'),
        ),
    ]
