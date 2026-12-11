"""Cowork: Übersicht (nur Superuser) und REST-API für die Meldungen von Claude Cowork.

    POST /cowork/api/checks     {"connector": "Gmail", "status": "ok", "info": "…"}  oder {"checks": [{…}, …]}
    POST /cowork/api/worklog    {"title": "Posteingang", "status": "ok", "info": "…"} oder {"entries": [{…}, …]}

Auth nur per "Authorization: Bearer <COWORK_API_KEY>"; die Session gilt hier nicht (CSRF ist deshalb aus),
und der Key öffnet keine anderen Bereiche. Antworten immer JSON.
"""

import json
import logging

from django.http import JsonResponse
from django.shortcuts import render
from django.views.decorators.csrf import csrf_exempt

from core.access import has_bearer_token, superuser_required

from .models import ConnectorCheck, WorkLog
from .services import ReportError, latest_checks, report_checks, report_work

logger = logging.getLogger(__name__)

KEY_SETTING = 'COWORK_API_KEY'
ROWS = 100


@superuser_required
def index(request):
    return render(request, 'cowork/index.html', {
        'latest': latest_checks(),
        'checks': ConnectorCheck.objects.all()[:ROWS],
        'work': WorkLog.objects.all()[:ROWS],
        'rows': ROWS,
    })


def _report_api(list_key, report):
    @csrf_exempt
    def view(request):
        if not has_bearer_token(request, KEY_SETTING):
            response = JsonResponse({'error': 'Unauthorized'}, status=401)
            response['WWW-Authenticate'] = 'Bearer realm="lc-app-cowork"'
            return response
        if request.method != 'POST':
            return JsonResponse({'error': 'Method not allowed'}, status=405, headers={'Allow': 'POST'})
        try:
            body = json.loads(request.body)
        except ValueError:
            return JsonResponse({'error': 'Invalid JSON'}, status=400)
        if not isinstance(body, dict):
            return JsonResponse({'error': 'Expected a JSON object'}, status=400)
        try:
            result = report(body[list_key] if list_key in body else [body])
        except ReportError as exc:
            return JsonResponse({'error': str(exc)}, status=400)
        except Exception:
            logger.exception('Cowork-Meldung (%s) fehlgeschlagen', list_key)
            return JsonResponse({'error': 'Internal Server Error'}, status=500)
        return JsonResponse(result, status=201)
    return view


api_checks = _report_api('checks', report_checks)
api_worklog = _report_api('entries', report_work)
