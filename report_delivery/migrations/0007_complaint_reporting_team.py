from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [('report_delivery', '0006_yearly_frequency')]
    operations = [
        migrations.AddField(
            model_name='reportschedule',
            name='reporting_team',
            field=models.CharField(max_length=3, blank=True, choices=[('JBL', 'JBL'), ('HB', 'HB')],
                db_comment='Reporting team for Complaints schedules. Blank retains the original JBL scope.'),
        ),
    ]
