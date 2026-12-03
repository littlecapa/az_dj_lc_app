"""Maschinelle Trigger für Hintergrund-Jobs, z. B. von einem externen Scheduler.

    POST /fintech/trigger/api/<name>/      Authorization: Bearer <TRIGGER_API_KEY>

Gedacht für kurze, wiederholbare Teilläufe: jeder Aufruf muss deutlich unter dem Gunicorn-Timeout (180 s)
bleiben. Antwort immer JSON. Auth nur per TRIGGER_API_KEY — FINTECH_API_KEY und Admin-Session gelten hier
bewusst nicht (CSRF ist aus, weil es keine Session-Auth gibt), der Trigger-Key öffnet umgekehrt nichts anderes.

Neuen Trigger anbinden: Funktion ``(request) -> dict`` schreiben und in TRIGGERS eintragen. Fehlerhafte
Parameter als TriggerError melden (→ 400). Lange Jobs vorher in Teilläufe zerlegen (wie update_prices
--percent), sonst läuft der Aufruf in den Timeout.
"""

import io
import logging

from django.core.management import call_command
from django.http import HttpResponseNotAllowed, JsonResponse
from django.views.decorators.csrf import csrf_exempt

from core.access import has_bearer_token

logger = logging.getLogger(__name__)

KEY_SETTING = 'TRIGGER_API_KEY'
DEFAULT_PERCENT = 10


class TriggerError(ValueError):
    """Ungültige Parameter → HTTP 400."""


def _param(request, name):
    return request.GET.get(name) or request.POST.get(name)


def _update_price(request):
    """Round-Robin-Kursupdate: ?percent=10 → 10 % der Assets, deren letzter Abrufversuch am längsten her ist."""
    from fintech.management.commands.update_prices import Command

    raw = _param(request, 'percent')
    try:
        percent = float(raw) if raw not in (None, '') else DEFAULT_PERCENT
    except ValueError:
        raise TriggerError(f'percent muss eine Zahl sein, nicht {raw!r}')
    if not 0 < percent <= 100:
        raise TriggerError('percent muss größer als 0 und höchstens 100 sein')

    command = Command(stdout=io.StringIO(), stderr=io.StringIO())
    call_command(command, percent=percent)
    return {'percent': percent, **command.results}


TRIGGERS = {
    'update_price': _update_price,
}


@csrf_exempt
def trigger_api(request, name):
    if not has_bearer_token(request, KEY_SETTING):
        response = JsonResponse({'error': 'Unauthorized'}, status=401)
        response['WWW-Authenticate'] = 'Bearer realm="lc-app-trigger"'
        return response
    if request.method != 'POST':
        return HttpResponseNotAllowed(['POST'])
    trigger = TRIGGERS.get(name)
    if trigger is None:
        return JsonResponse({'error': f'Unbekannter Trigger: {name}', 'triggers': sorted(TRIGGERS)}, status=404)

    try:
        result = trigger(request)
    except TriggerError as exc:
        return JsonResponse({'trigger': name, 'error': str(exc)}, status=400)
    except Exception as exc:  # Antwort bleibt JSON, damit der Scheduler den Fehler sieht
        logger.exception('Trigger %s fehlgeschlagen', name)
        return JsonResponse({'trigger': name, 'error': f'{type(exc).__name__}: {exc}'}, status=500)
    return JsonResponse({'trigger': name, 'ok': True, **result})
