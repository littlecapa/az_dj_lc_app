"""Meldungen von Claude Cowork speichern — gemeinsame Logik für REST-API (views.py) und MCP (mcp_server.py).

Ein Aufruf wird ganz oder gar nicht gespeichert: Ist ein Eintrag ungültig, kommt ReportError (→ 400).
"""

import datetime
from zoneinfo import ZoneInfo

from django.db import transaction
from django.utils import timezone
from django.utils.dateparse import parse_datetime

from telegram_app.libs.telegram_api import send_telegram_message

from .models import ConnectorCheck, WorkLog

MAX_ENTRIES = 50
MAX_INFO = 2000
MAX_TELEGRAM = 4000  # Telegram erlaubt 4096 Zeichen je Nachricht
LOCAL_TZ = ZoneInfo('Europe/Berlin')


class ReportError(ValueError):
    """Ungültige Meldung → HTTP 400."""


def _entries(entries):
    if not isinstance(entries, list) or not entries:
        raise ReportError('Expected a non-empty list of entries')
    if len(entries) > MAX_ENTRIES:
        raise ReportError(f'At most {MAX_ENTRIES} entries per call')
    if not all(isinstance(e, dict) for e in entries):
        raise ReportError('Every entry must be an object')
    return entries


def _text(entry, field, max_length):
    value = entry.get(field)
    if not isinstance(value, str) or not value.strip():
        raise ReportError(f"'{field}' is required")
    value = value.strip()
    if len(value) > max_length:
        raise ReportError(f"'{field}' must not be longer than {max_length} characters")
    return value


def _status(entry, model):
    status = entry.get('status')
    if status not in model.Status.values:
        raise ReportError(f"'status' must be one of: {', '.join(model.Status.values)}")
    return status


def _info(entry):
    info = entry.get('info')
    if info is None:
        return ''
    if not isinstance(info, str):
        raise ReportError("'info' must be a string")
    return info.strip()[:MAX_INFO]


def _time(entry, field):
    """Optionaler Zeitpunkt (ISO); ohne Zeitzone = Ortszeit Berlin, Zukunft wird auf jetzt gesetzt."""
    now = timezone.now()
    raw = entry.get(field)
    if raw in (None, ''):
        return now
    try:
        value = parse_datetime(raw) if isinstance(raw, str) else None
        if value is not None and timezone.is_naive(value):
            value = value.replace(tzinfo=LOCAL_TZ)
        value = value and value.astimezone(datetime.timezone.utc)
    except (ValueError, OverflowError):
        value = None
    if value is None:
        raise ReportError(f"'{field}' must be an ISO date-time, e.g. 2026-12-11T07:00:00+01:00")
    return min(value, now)


def _alert_text(failed):
    lines = [f'⚠️ Cowork: {len(failed)} Connector-Prüfung(en) fehlgeschlagen']
    for check in failed:
        when = check.checked_at.astimezone(LOCAL_TZ)
        info = check.info if len(check.info) <= 300 else check.info[:300] + '…'
        lines.append(f"\n❌ {check.connector} ({when:%d.%m. %H:%M})" + (f'\n{info}' if info else ''))
    text = '\n'.join(lines)
    return text if len(text) <= MAX_TELEGRAM else text[:MAX_TELEGRAM] + '…'


def report_checks(entries):
    """Connector-Prüfungen speichern; Fehlschläge gehen gesammelt als eine Telegram-Nachricht raus."""
    checks = [ConnectorCheck(connector=_text(e, 'connector', 100), status=_status(e, ConnectorCheck),
                             info=_info(e), checked_at=_time(e, 'checked_at')) for e in _entries(entries)]
    with transaction.atomic():
        for check in checks:
            check.save()

    # Erst speichern, dann melden: Scheitert Telegram, bleibt das Protokoll trotzdem erhalten.
    failed = [c for c in checks if c.status == ConnectorCheck.Status.ERROR]
    alert_sent = bool(failed) and send_telegram_message(_alert_text(failed), trigger='cowork_connector_check')
    if alert_sent:
        ConnectorCheck.objects.filter(pk__in=[c.pk for c in failed]).update(alert_sent=True)
    return {'saved': len(checks), 'failed': [c.connector for c in failed], 'alert_sent': alert_sent}


def report_work(entries):
    """Einträge ins Arbeitsprotokoll schreiben (ohne Telegram-Meldung)."""
    logs = [WorkLog(title=_text(e, 'title', 200), status=_status(e, WorkLog), info=_info(e),
                    logged_at=_time(e, 'logged_at')) for e in _entries(entries)]
    with transaction.atomic():
        for log in logs:
            log.save()
    return {'saved': len(logs)}


def latest_checks():
    """Je Connector die jüngste Prüfung, Fehler zuerst."""
    latest = {}
    since = timezone.now() - datetime.timedelta(days=30)
    for check in ConnectorCheck.objects.filter(checked_at__gte=since):
        latest.setdefault(check.connector.casefold(), check)
    return sorted(latest.values(), key=lambda c: (c.status == ConnectorCheck.Status.OK, c.connector.casefold()))
