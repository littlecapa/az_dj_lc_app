"""Round Robin für Teilläufe von Server-Tasks (z. B. update_news --percent 10).

Jeder Aufruf nimmt nur einen Anteil der Elemente: die ohne bisherigen Versuch zuerst, dann die mit dem
ältesten Versuch. Der Versuch wird vor der Arbeit am Element vermerkt (mark), auch wenn sie danach
fehlschlägt — so kommt nach 100/x Läufen jedes Element einmal dran und ein dauerhaft kaputtes Element
blockiert nicht die anderen. Elemente, die wegen des Zeitbudgets gar nicht angefasst wurden, bleiben
unmarkiert und kommen im nächsten Lauf zuerst dran.

update_prices nutzt dafür das eigene Feld Asset.price_attempted_at, alle anderen Jobs RoundRobinMark.
"""

import math
import time
from datetime import datetime, timezone as dt_timezone

from django.core.management.base import CommandError
from django.utils import timezone

from .models import RoundRobinMark

# Zeitbudget je Teillauf in Sekunden: Gunicorn bricht nach 180 s ab, Azure nach 230 s.
DEFAULT_TIME_BUDGET = 120
_EPOCH = datetime(1970, 1, 1, tzinfo=dt_timezone.utc)


def check_percent(percent):
    if percent is not None and not (0 < percent <= 100):
        raise CommandError('--percent muss größer als 0 und höchstens 100 sein.')


def share(items, percent):
    """Anzahl der Elemente für einen Teillauf (aufgerundet, mindestens 1 bei nicht leerer Liste)."""
    count = items if isinstance(items, int) else len(items)
    return math.ceil(count * percent / 100)


def pick(job, items, percent, key=str, total=None):
    """Die nächsten *percent* % von *items* für *job*, ältester Versuch zuerst (stabil bei Gleichstand).

    *total*: Bezugsgröße für den Anteil, falls *items* nur die gerade fälligen Elemente sind (z. B. 10 % aller
    Assets, aber nur aus denen mit abgelaufenen Daten)."""
    marks = dict(RoundRobinMark.objects.filter(job=job).values_list('key', 'attempted_at'))
    ordered = sorted(items, key=lambda item: marks.get(str(key(item))[:200], _EPOCH))
    return ordered[:share(total if total is not None else items, percent)]


def mark(job, item_key):
    RoundRobinMark.objects.update_or_create(job=job, key=str(item_key)[:200],
                                            defaults={'attempted_at': timezone.now()})


class Budget:
    """Zeitbudget eines Teillaufs; None = unbegrenzt."""

    def __init__(self, seconds):
        self.seconds = seconds
        self.started = time.monotonic()

    @property
    def exhausted(self):
        return self.seconds is not None and time.monotonic() - self.started >= self.seconds

    @property
    def elapsed(self):
        return round(time.monotonic() - self.started, 1)
