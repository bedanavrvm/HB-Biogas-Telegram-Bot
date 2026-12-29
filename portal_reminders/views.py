import json

from django.http import JsonResponse

from .delivery import run
from .models import Delivery
from .policy import STAGES, groups, manages, name, people, policy, preferences, save, save_preferences
from .worklist import NAIROBI


def settings_response(request):
    actor = getattr(request, 'portal_user', None)
    if not actor or not actor.is_active:
        return JsonResponse({'ok': False, 'error': 'Open Portal as a staff member.'}, status=403)
    try:
        data = json.loads(request.body) if request.method == 'POST' else {}
        if not isinstance(data, dict):
            raise ValueError('Invalid settings.')
        action = data.get('action', 'load')
        if isinstance(action, str) and action.startswith('teams_'):
            from .teams import settings
            try:
                return JsonResponse({'ok': True, 'data': settings(actor, data)})
            except PermissionError:
                return JsonResponse({'ok': False, 'error': 'Portal team access required.'}, status=403)
        if action == 'preferences':
            save_preferences(actor, data.get('channels'))
            return JsonResponse({'ok': True})
        allowed = {str(g.pk): g for g in groups() if manages(actor, g)}
        result = dict(channels=preferences(actor), groups={k: g.display_name or g.group_id for k,g in allowed.items()})
        if not allowed and action == 'load':
            return JsonResponse({'ok': True, 'data': result})
        group = allowed.get(str(data.get('group') or request.GET.get('group') or next(iter(allowed), '')))
        if not group:
            return JsonResponse({'ok': False, 'error': 'Group-wide Portal IT access required.'}, status=403)
        result['group'] = str(group.pk)
        if action == 'save':
            result['policy'] = save(group, actor, data)
        elif action in ('preview', 'send'):
            if data.get('version') != policy(group)['version']:
                raise ValueError('Reload settings before sending.')
            key = request.miniapp_request_id if action == 'send' else ''
            if action == 'send' and not key:
                raise ValueError('A send request ID is required.')
            result['run'] = run(group, apply=bool(key), command=f'manual:{actor.pk}:{key}' if key else '',
                                actor=actor, budget=6)
        elif action == 'load':
            result.update(stages=STAGES, policy=policy(group),
                staff={pk: name(user) for pk,(user, _) in people(group).items()},
                branches=sorted(set(group.portal_cases.values_list('branch', flat=True)) - {''}))
        else:
            raise ValueError('Invalid settings action.')
        result['history'] = [dict(reference=d.reference, stage=d.stage, channel=d.channel,
            recipient=d.recipient, state=d.state, at=d.created_at.astimezone(NAIROBI).strftime('%d/%m/%Y %H:%M'))
            for d in Delivery.objects.filter(group=group).order_by('-pk')[:50]]
        return JsonResponse({'ok': True, 'data': result})
    except (TypeError, json.JSONDecodeError):
        return JsonResponse({'ok': False, 'error': 'Invalid Portal reminder settings.'}, status=400)
    except ValueError as exc:
        return JsonResponse({'ok': False, 'error': str(exc)}, status=400)
