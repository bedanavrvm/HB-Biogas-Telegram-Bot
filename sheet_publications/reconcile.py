"""Rotate through recent receipts. Never guess an owner or overwrite a differing value."""
from collections import Counter

from complaint_publications.services import SHEET_OPERATION
from core.models import ComplaintCaseControl, GroupSheetConfiguration, IntegrationOperation as Job, JawabuFarmerMaster
from core.services.complaint_publication import snapshot_values
from core.services.group_config import GroupConfig
from core.services.jawabu_master import (header_lookup_from_headers, master_cell_requests,
    master_hbg_deposit_column_indexes, resolve_master_sheet_layout, MASTER_SYSTEM_HEADERS)
from core.services.jawabu_pipeline import _project_master_changes
from core.services.portal_publication import MASTER_OPERATION, _destination_for_farmer
from core.services.sheet_columns import NamedColumns, column_letter, verify_values
from core.services.sheets import GoogleSheetsService
from .models import PublicationState
from .quota import metered



def positions(keys, start, records):
    counts = Counter(keys)
    return {key: i for i, key in enumerate(keys, start) if key and key in records and counts[key] == 1}


def compare(service, group, records, *, complaints, repair=False):
    from complaint_publications.management.commands.refresh_complaint_links import refresh
    from core.services.complaint_cases import resolution_comments_text
    sheet = service._sheet
    if complaints:
        start, headers = service.data_start_row, service._header_values()
        owner, required = service.schema.header('complaint_id'), service.sheet_columns
    else:
        _, start, headers = resolve_master_sheet_layout(sheet, group.workflow)
        owner, required = 'Master Record ID', MASTER_SYSTEM_HEADERS
    layout = NamedColumns(headers)
    for name in required:
        layout.column(name)
    column = layout.column(owner)
    letter = column_letter(column)
    data = sheet.batch_get([f'{letter}{start}:{letter}'], major_dimension='COLUMNS')[0]
    found = positions([str(k).strip() for k in data[0]] if data else [], start, records)
    result = Counter(missing_or_duplicate=len(records)-len(found))
    if not found:
        return result
    pages = sheet.batch_get([f'{n}:{n}' for n in found.values()], value_render_option='UNFORMATTED_VALUE')
    for (key, number), page in zip(found.items(), pages, strict=True):
        row = list(page[0]) if page else []
        row.extend([''] * (len(headers)-len(row)))
        if str(row[column-1]) != key:
            result['moved'] += 1
            continue
        case = records[key]
        if complaints:
            updates, runs = snapshot_values(case)
            values = service.schema.update_values_by_header(updates)
            allowed = {service.schema.normalize(h) for h in service.case_update_writable_columns}
            expected = {i: service._complaint_projection_value(h, values[h])
                        for i, h in enumerate(layout.fingerprint) if h in allowed and h in values}
        else:
            changes = {}
            projected = row.copy()
            dates, times = _project_master_changes(case, headers, header_lookup_from_headers(headers), projected, changes)
            _, expected = master_cell_requests(sheet.id, number, projected, headers, changes.keys(),
                dates, times, master_hbg_deposit_column_indexes(headers))
        try:
            verify_values(row, expected)
        except ValueError:
            result['review'] += 1
            if complaints and runs.get('resolution_comments'):
                idx = layout.column(service.schema.header('resolution_comments'))-1
                if row[idx] == resolution_comments_text(case) and row[idx] != expected.get(idx, row[idx]):
                    result['link_candidates'] += 1
                    if repair and refresh(case, service, True, comments_only=True) == 'refreshed':
                        result['refreshed'] += 1
        else:
            result['matched'] += 1
    return result


@metered()
def sample(*, repair=False, advance=False):
    # Inspect one destination per tick, bounded to its last 500 successful receipts.
    targets = []
    for config in GroupSheetConfiguration.objects.filter(enabled=True).order_by('pk'):
        group = GroupConfig(**config.as_group_config_kwargs())
        workflow = group.workflow
        if workflow.get('type', 'case') == 'case' and group.complaint_sheet_projection_enabled and group.sheet_id:
            targets.append((group, group.sheet_id, group.sheet_name, True))
        elif workflow.get('master_sync_enabled'):
            book = workflow.get('master_sheet_id') or group.sheet_id
            if book:
                for tab in (workflow.get('master_sheet_name') or 'Master Data', workflow.get('eco_conserve_sheet_name') or 'Eco-conserve'):
                    targets.append((group, book, tab, False))
    if not targets:
        return {}
    state = PublicationState.objects.filter(pk='sample').values_list('data', flat=True).first() or {}
    index = state.get('index', 0)
    group, book, tab, complaints = targets[index % len(targets)]
    jobs = Job.objects.filter(status=Job.STATUS_SUCCEEDED)
    if complaints:
        jobs = jobs.filter(operation_type=SHEET_OPERATION, metadata__group_id=group.group_id)
    else:
        jobs = jobs.filter(operation_type=MASTER_OPERATION, metadata__destination={
            'spreadsheet': book, 'tab': tab, 'group_id': str(group.group_id)})
    ids = list(dict.fromkeys(jobs.order_by('-completed_at').values_list('source_id', flat=True)[:500]))
    offset = (index // len(targets) * 10) % len(ids) if ids else 0
    ids = ids[offset:offset+10]
    if advance:
        PublicationState.objects.update_or_create(pk='sample', defaults={'data': {'index': index+1}})
    if complaints:
        records = {c.reference_number: c.parsed_message for c in ComplaintCaseControl.objects.filter(
            pk__in=ids, addressed_to='HB', parsed_message__group_id=group.group_id, parsed_message__synced_to_sheets=True,
            sync_status='success').select_related('parsed_message')}
    else:
        records = {str(f.pk): f for f in JawabuFarmerMaster.objects.filter(pk__in=ids, group_configuration__group_id=group.group_id)
                   if (_destination_for_farmer(f, MASTER_OPERATION) or {}).get('tab') == tab}
    if not records:
        return {}
    service = GoogleSheetsService.get_instance(sheet_id=book, sheet_name=tab,
        sheet_schema=group.sheet_schema_config if complaints else None)
    if not service.is_available() or (complaints and not service._is_strict_complaint_register):
        return {'unavailable': 1}
    return dict(compare(service, group, records, complaints=complaints, repair=repair))
