"""Authenticated FCA transport using Portal's existing security boundary."""
from datetime import date, datetime, time, timedelta
import json

from django.contrib.auth import get_user_model
from django.core.exceptions import PermissionDenied, ValidationError
from django.core import signing
from django.db.models import Q
from django.http import Http404, HttpResponse, JsonResponse
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_http_methods
from django.utils import timezone
from django.urls import reverse

from core.models import AccessGrant, JawabuPipelineEvent
from core.services.portal_search import case_search
from core.services.telegram_identity import user_access
from .portal_views import portal_auth_required, _portal_request_data
from portal_fca.models import Fca
from portal_fca import services as svc, documents


def actor(request):
    user = getattr(request, 'portal_user', None)
    access = getattr(request, 'portal_access', None)
    if not svc.allowed(user, access, 'portal.fca.view'):
        raise PermissionDenied
    return user, access


def get_fca(request, fca_id, write=False):
    user, access = actor(request)
    try:
        fca = Fca.objects.select_related('number_record').get(pk=fca_id)
    except (Fca.DoesNotExist, ValidationError):
        raise Http404
    if not svc.can_open(fca, user, access, write=write):
        raise PermissionDenied
    return fca, user, access


def payload(request, fca, user, access):
    report = svc.current_report(fca)
    digest = svc.report_hash(report)
    links = {}
    if report:
        token = signing.dumps({'fca': str(fca.pk), 'actor': user.pk, 'revision': fca.revision, 'report_hash': digest}, salt='portal-fca-download')
        links = {kind: request.build_absolute_uri(reverse('portal_fca_download', kwargs={'token': token, 'format': kind})) for kind in ('xlsx', 'pdf')}
    return dict(ok=True, fca=svc.serialize(fca, user, access, report), html=documents.html(report, fca.reference),
                report_hash=digest, downloads=links, filenames={kind: documents.filename(fca, kind) for kind in links})


def card_hub(fca, user, access, *, case_lookup=None):
    rows = fca.report.get('rows', fca.rows)
    if any('county' in row for row in rows):
        return documents.hub(rows)
    # Legacy cards can show current accessible counties; saved documents stay frozen.
    cases = svc.require_rows(user, access, rows, 'portal.fca.view', case_lookup=case_lookup)
    return documents.hub([dict(county=farmer.county or '') for farmer in cases.values()])


@require_http_methods(['GET'])
@portal_auth_required
def portal_fca_options(request):
    user, access = actor(request)
    if not svc.allowed(user, access, 'portal.fca.write'):
        raise PermissionDenied
    try:
        day = date.fromisoformat(request.GET.get('date') or timezone.localdate().isoformat())
    except ValueError:
        return JsonResponse({'ok': False, 'error': 'Choose a valid visit date.'}, status=400)
    search = request.GET.get('search', '').strip()
    qs = svc.scoped_cases(user, access)
    if len(search) < 2:
        qs = qs.none()
    elif request.GET.get('kind') != 'collection':
        from core.services.jawabu_pipeline import jbl_visit_queue
        start = timezone.make_aware(datetime.combine(day, time.min))
        events = JawabuPipelineEvent.objects.filter(
            Q(action='jbl_visit_completed', new_values__visit_date=day.isoformat()) |
            Q(action='jbl_outcome_recorded', occurred_at__gte=start, occurred_at__lt=start + timedelta(days=1)))
        qs = qs.filter(Q(pk__in=jbl_visit_queue().values('pk')) | Q(jbl_visit_date=day) | Q(pk__in=events.values('farmer_id')))
    if search:
        qs = qs.filter(case_search(search) | Q(national_id__icontains=search) | Q(primary_phone__icontains=search))
    from hb_operations.deposits import deposit_state
    cases = [dict(id=str(f.pk), **svc.identity(f), **svc.scope_for(f), deposit_hold=deposit_state(f)['deposit_hold'],
                  logged=f.jbl_visit_date == day or bool(svc.visit_result(f, day)['event_id'])) for f in qs.order_by('customer_name', 'pk')[:30]]
    officer_search = request.GET.get('officer_search', '').strip()[:255]
    people = get_user_model().objects.filter(is_active=True).filter(
        Q(pk__in=AccessGrant.objects.filter(workflow='jawabu_portal', active=True).values('user_id')) | Q(pk=user.pk))
    if officer_search:
        if len(officer_search) < 2:
            people = people.none()
        else:
            for word in officer_search.split():
                people = people.filter(Q(first_name__icontains=word) | Q(last_name__icontains=word) | Q(username__icontains=word))
    else:
        try:
            ids = [int(value) for value in request.GET.get('participant_ids', str(user.pk)).split(',')]
            if len(ids) > 10:
                raise ValueError
        except ValueError:
            return JsonResponse({'ok': False, 'error': 'Choose one to ten participating officers.'}, status=400)
        people = people.filter(pk__in=ids)
    officers = []
    for person in people.order_by('first_name', 'last_name', 'username').iterator():
        if svc.allowed(person, user_access(person, 'jawabu_portal'), 'portal.fca.write'):
            officers.append(dict(id=person.pk, name=person.get_full_name() or person.username))
            if len(officers) == 21:
                break
    return JsonResponse(dict(ok=True, cases=cases, officers=officers[:20], officers_more=len(officers) > 20,
                             scopes=svc.collection_scopes(user, access), actor_id=user.pk))


@require_http_methods(['GET'])
@portal_auth_required
def portal_fca_list(request):
    user, access = actor(request)
    status = request.GET.get('status', 'all')
    if status not in {'all', 'ongoing', 'closed'}:
        return JsonResponse({'ok': False, 'error': 'Choose a valid FCA status.'}, status=400)
    qs = Fca.objects.select_related('number_record').prefetch_related('participants')
    if request.GET.get('date'):
        try:
            qs = qs.filter(visit_date=date.fromisoformat(request.GET['date']))
        except ValueError:
            return JsonResponse({'ok': False, 'error': 'Choose a valid date.'}, status=400)
    decision = svc.portal_access_decision(user, 'portal.fca.view', access=access)
    if not decision.technical_override and not {'OPERATIONS_ADMIN','BUSINESS_ADMIN'}.intersection(decision.roles):
        qs = qs.filter(Q(creator=user) | Q(officer_memberships__officer=user)).distinct()
    candidates = list(qs)
    ids = {row['case_id'] for f in candidates for row in f.rows + (f.report.get('rows', []) if f.report else []) if row.get('case_id')}
    cases = {str(f.pk): f for f in svc.JawabuFarmerMaster.objects.filter(pk__in=ids).select_related('product')}
    visible = [f for f in candidates if svc.can_open(f, user, access, case_lookup=cases)]
    if request.GET.get('choices') == '1':
        return JsonResponse(dict(ok=True, items=[dict(id=str(f.pk), reference=f.reference,
            visit_date=f.visit_date.isoformat()) for f in visible]))
    total = len(visible)
    if status != 'all':
        visible = [f for f in visible if f.status == status]
    try:
        page = max(1, int(request.GET.get('page', 1)))
    except ValueError:
        page = 1
    return JsonResponse(dict(ok=True, items=[dict(id=str(f.pk), reference=f.reference, visit_date=f.visit_date.isoformat(),
        generated_at=documents.timestamp(f.report.get('generated_at', '')), row_count=len(f.rows), status=f.status,
        completed=bool(f.completed_at),
        hub=card_hub(f, user, access, case_lookup=cases),
        officers=f.report.get('officers') or [person.get_full_name() or person.username for person in f.participants.all()],
        appraisal_count=sum(r['kind'] == 'appraisal' for r in f.rows),
        collection_count=sum(r['kind'] == 'collection' for r in f.rows)) for f in visible[(page-1)*20:page*20]],
        total=total, page=page, more=len(visible) > page*20))


@require_http_methods(['GET'])
@portal_auth_required
def portal_fca_detail(request, fca_id):
    fca, user, access = get_fca(request, fca_id)
    return JsonResponse(payload(request, fca, user, access))


# Signed Telegram identity, never cookie-only authentication, protects these POSTs.
@csrf_exempt
@require_http_methods(['POST'])
@portal_auth_required
def portal_fca_preview(request):
    user, access = actor(request)
    body = _portal_request_data(request)
    try:
        previous = get_fca(request, body['id'], write=True)[0] if body.get('id') else None
        if previous and previous.completed_at:
            raise svc.FcaError('This FCA is complete and cannot be changed.')
        day, officers, rows = svc.clean_plan(user, access, body, previous)
        report = svc.project(day, officers, rows, include_outcomes=day <= timezone.localdate(),
                             prepared_by=user.get_full_name() or user.username)
        svc.retain_approval(previous, report, officers)
        warnings = svc.duplicate_warnings(day, rows, user, access, previous.pk if previous else None)
        return JsonResponse(dict(ok=True, rows=rows, html=documents.html(report, previous.reference if previous else 'Preview'), warnings=warnings))
    except svc.FcaError as exc:
        return JsonResponse(dict(ok=False, error=str(exc)), status=400)


@csrf_exempt
@require_http_methods(['POST'])
@portal_auth_required
def portal_fca_save(request, fca_id=None):
    user, access = actor(request)
    try:
        fca = svc.save_plan(user, access, _portal_request_data(request), request.miniapp_request_id, fca_id)
    except Fca.DoesNotExist:
        raise Http404
    except svc.FcaError as exc:
        return JsonResponse(dict(ok=False, error=str(exc)), status=409)
    return JsonResponse(payload(request, fca, user, access))


@require_http_methods(['GET'])
def portal_fca_download(request, token, format):
    # Native Telegram downloads cannot attach initData; bind an expiring exact
    # copy token and recheck live membership and complete grants at disclosure.
    try:
        proof = signing.loads(token, salt='portal-fca-download', max_age=600)
        fca = Fca.objects.get(pk=proof['fca'], revision=proof['revision'])
        user = get_user_model().objects.get(pk=proof['actor'], is_active=True)
    except (signing.BadSignature, KeyError, ValueError, Fca.DoesNotExist, get_user_model().DoesNotExist):
        raise Http404
    access = user_access(user, 'jawabu_portal')
    if not svc.can_open(fca, user, access):
        raise PermissionDenied
    report = svc.current_report(fca)
    if format not in {'xlsx', 'pdf'} or proof.get('report_hash') != svc.report_hash(report):
        raise Http404
    content = documents.excel(report, fca.reference) if format == 'xlsx' else documents.pdf(report, fca.reference)
    response = HttpResponse(content, content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet' if format == 'xlsx' else 'application/pdf')
    response['Content-Disposition'] = f'attachment; filename="{documents.filename(fca, format)}"'
    # Telegram Web needs this alongside Content-Disposition for native downloads.
    response['Access-Control-Allow-Origin'] = 'https://web.telegram.org'
    response['Cache-Control'] = 'private, no-store'
    return response
