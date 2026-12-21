from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('report_delivery', '0007_complaint_reporting_team'),
    ]

    operations = [
        migrations.AddField(
            model_name='reportschedule',
            name='comparison',
            field=models.CharField(blank=True, choices=[('matched', 'Same elapsed period'), ('full', 'Full previous period'), ('none', 'No comparison')], db_comment='Complaints comparison baseline. Blank retains existing comparisons.', max_length=8),
        ),
        migrations.AddField(
            model_name='reportschedule',
            name='coverage',
            field=models.CharField(blank=True, choices=[('current', 'Current period to date'), ('completed', 'Previous completed period')], db_comment='Complaints reporting window. Blank retains completed periods.', max_length=10),
        ),
        migrations.AddField(
            model_name='reportschedule',
            name='reporting_period',
            field=models.CharField(blank=True, choices=[('daily', 'Day'), ('weekly', 'Week'), ('monthly', 'Month'), ('quarterly', 'Quarter'), ('yearly', 'Year')], db_comment='Complaints calendar unit. Blank follows the delivery cadence.', max_length=12),
        ),
    ]
