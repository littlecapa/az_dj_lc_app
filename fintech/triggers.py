"""Maschinelle Trigger für Hintergrund-Jobs, z. B. von einem externen Scheduler.

    POST /fintech/trigger/api/<name>/      Authorization: Bearer <TRIGGER_API_KEY>

Gedacht für kurze, wiederholbare Teilläufe: jeder Aufruf muss deutlich unter dem Gunicorn-Timeout (180 s)
bleiben. Antwort immer JSON. Auth nur per TRIGGER_API_KEY — FINTECH_API_KEY und Admin-Session gelten hier
bewusst nicht (CSRF ist aus, weil es keine Session-Auth gibt), der Trigger-Key öffnet umgekehrt nichts anderes.

Trigger (alle mit ?percent=X, Default 10, Round Robin + Zeitbudget 120 s):
    update_price         python manage.py update_prices --percent X
    update_etf_holdings  python manage.py update_etf_holdings --percent X
    update_news          python manage.py update_news --percent X
    update_week52        python manage.py update_week52 --percent X

Neuen Trigger anbinden: Management-Command mit --percent/--time-budget und self.results bauen (Muster:
update_news, Reihenfolge über tasks/rotation.py) und mit _command_trigger(...) in TRIGGERS eintragen —
oder eine eigene Funktion ``(request) -> dict``. Fehlerhafte Parameter als TriggerError melden (→ 400).
Die Leisure-Vorschläge (Claude-Routinen) laufen nicht hier, sondern über den API-Trigger der Routine selbst.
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


def _percent(request):
    raw = _param(request, 'percent')
    try:
        percent = float(raw) if raw not in (None, '') else DEFAULT_PERCENT
    except ValueError:
        raise TriggerError(f'percent muss eine Zahl sein, nicht {raw!r}')
    if not 0 < percent <= 100:
        raise TriggerError('percent muss größer als 0 und höchstens 100 sein')
    return percent


def _command_trigger(command_name):
    """Trigger, der den Management-Command *command_name* mit --percent aufruft und dessen results liefert.
    Als regulärer Lauf protokolliert (TaskRun), weil --percent keine untracked_option ist."""
    def run(request):
        from importlib import import_module
        percent = _percent(request)
        command = import_module(f'fintech.management.commands.{command_name}').Command(
            stdout=io.StringIO(), stderr=io.StringIO())
        call_command(command, percent=percent)
        return {'percent': percent, **command.results}
    run.__name__ = f'trigger_{command_name}'
    return run


TRIGGERS = {
    'update_price': _command_trigger('update_prices'),
    'update_etf_holdings': _command_trigger('update_etf_holdings'),
    'update_news': _command_trigger('update_news'),
    'update_week52': _command_trigger('update_week52'),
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
