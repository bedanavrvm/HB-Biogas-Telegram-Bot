from django.core.management.base import BaseCommand

from portal_reminders.delivery import run
from portal_reminders.policy import groups


class Command(BaseCommand):
    help = 'Preview Portal reminders. --apply sends scheduled reminders after the configured Nairobi time.'

    def add_arguments(self, parser):
        parser.add_argument('--apply', action='store_true')

    def handle(self, **options):
        for group in groups():
            result = run(group, apply=options['apply'])
            rows = result.pop('items', [])
            for row in rows:
                if row['ready']:
                    reason = ', '.join(row.get('issues', [])) or row['timing']
                    self.stdout.write(f"{row['reference']} | {row['stage']} | {reason}")
            self.stdout.write(f"Group {group.pk} | {sum(r['ready'] for r in rows)} due | {result}")
