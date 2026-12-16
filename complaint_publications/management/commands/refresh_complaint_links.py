from django.core.management.base import BaseCommand, CommandError

from core.models import ParsedMessage
from core.services.complaint_cases import (
    latest_resolution_text, resolution_history_text, resolution_sheet_cells,
)
from core.services.group_config import GroupRegistry
from core.services.miniapp_deletion_sheets import guarded_publication
from core.services.sheet_columns import NamedColumns
from core.services.sheets import get_sheets_service


def read_columns(service):
    headers = NamedColumns(service._header_values())
    fields = ('complaint_id', 'resolution_details', 'resolution_history')
    letters = [service._column_letter(headers.column(service.schema.header(field))) for field in fields]
    columns = service._sheet.batch_get([f'{col}{service.header_row + 1}:{col}' for col in letters],
                                       major_dimension='COLUMNS', value_render_option='FORMULA')
    return {field: column[0] if column else [] for field, column in zip(fields, columns, strict=True)}


@guarded_publication
def refresh(case, service, apply, preview=None):
    case.refresh_from_db()
    reference = case.complaint_control.reference_number
    values, runs = resolution_sheet_cells(case)
    if not runs:
        return 'no known links'
    columns = read_columns(service) if apply or preview is None else preview
    ids = columns['complaint_id']
    if not reference or ids.count(reference) != 1:
        return 'missing or duplicate row'
    row = ids.index(reference)
    original = {'resolution_details': latest_resolution_text(case),
                'resolution_history': resolution_history_text(case)}
    for field in runs:
        if row >= len(columns[field]) or columns[field][row] not in (original[field], values[field]):
            return 'review changed cell'
        if len(values[field]) > 50000:
            return 'review oversized cell'
    if not apply:
        return 'ready'
    if not service.update_case_row(reference, {k: values[k] for k in runs}, link_runs=runs):
        raise CommandError(f'Could not verify {reference}. Preview again before retrying.')
    return 'refreshed'


class Command(BaseCommand):
    help = 'Preview Drive links on existing JBL Complaint rows. Use --apply with reviewed references.'

    def add_arguments(self, parser):
        parser.add_argument('--group-id', required=True)
        parser.add_argument('--reference', action='append')
        parser.add_argument('--apply', action='store_true')

    def handle(self, *args, **options):
        refs = options['reference']
        if options['apply'] and not refs:
            raise CommandError('Specify each reviewed --reference to refresh.')
        group = GroupRegistry.get_instance().get_group(options['group_id'])
        if not (group and group.enabled and group.group_id == options['group_id']
                and group.complaint_sheet_projection_enabled and group.sheet_id):
            raise CommandError('Select an enabled Complaints group with its own Sheet.')
        service = get_sheets_service(sheet_id=group.sheet_id, sheet_name=group.sheet_name,
                                     sheet_schema=group.sheet_schema_config)
        if not service._is_strict_complaint_register or not service.is_available() or not service.validate_sheet_structure()[0]:
            raise CommandError('Complaint register unavailable or invalid.')
        cases = ParsedMessage.objects.filter(
            group_id=group.group_id, complaint_control__addressed_to='HB',
            complaint_control__reference_number__isnull=False,
            complaint_evidence__upload_status='success',
        ).distinct().order_by('complaint_control__reference_number')
        if refs:
            cases = cases.filter(complaint_control__reference_number__in=refs)
        preview = None if options['apply'] else read_columns(service)
        for case in cases:
            result = refresh(case, service, options['apply'], preview)
            self.stdout.write(f'{case.complaint_control.reference_number} {result or "paused"}')
