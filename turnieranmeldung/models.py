"""Voranmeldung zu den Blitz- und Schnellschachturnieren des SC Bonn Beuel.

Die Oberfläche für Spieler liegt auf der Vereins-Homepage (WordPress, Widget assets/js/anmeldung.js),
hier liegen nur Daten, REST-API (views.py) und Admin.
"""
import datetime
from zoneinfo import ZoneInfo

from django.conf import settings
from django.contrib.auth.hashers import check_password, make_password
from django.db import models
from django.utils import timezone

BERLIN = ZoneInfo('Europe/Berlin')

ART_BLITZ = 'blitz'
ART_SCHNELLSCHACH = 'schnellschach'
ARTEN = [
    (ART_BLITZ, 'Blitzturnier'),
    (ART_SCHNELLSCHACH, 'Schnellschachturnier'),
]

# Regel des Vereins: Blitz am 1., Schnellschach am 2. Dienstag im Monat, Start 20:00.
DIENSTAG_NR = {ART_BLITZ: 1, ART_SCHNELLSCHACH: 2}
BEGINN = datetime.time(20, 0)
# Online-Anmeldung bis zum Turniertag um diese Uhrzeit (danach vor Ort ab 19:30).
ANMELDESCHLUSS_UHRZEIT = datetime.time(18, 0)

# Nach so vielen falschen Geburtsdaten wird die Anmeldung für SPERRE gesperrt.
MAX_FEHLVERSUCHE = 5
SPERRE = datetime.timedelta(minutes=15)


def n_ter_dienstag(jahr, monat, n):
    erster = datetime.date(jahr, monat, 1)
    return erster + datetime.timedelta(days=(1 - erster.weekday()) % 7 + 7 * (n - 1))


class Turnier(models.Model):
    art = models.CharField(max_length=20, choices=ARTEN)
    datum = models.DateField()
    beginn = models.TimeField(default=BEGINN)
    anmeldeschluss = models.DateTimeField(
        blank=True, help_text='Leer = Turniertag 18:00 Uhr. Danach können Spieler online nichts mehr ändern.')
    aktiv = models.BooleanField(
        default=True, help_text='Aus = Turnier fällt aus; erscheint nicht auf der Homepage und wird nicht neu angelegt.')
    bemerkung = models.CharField(max_length=200, blank=True)

    class Meta:
        ordering = ['datum', 'art']
        constraints = [models.UniqueConstraint(fields=['art', 'datum'], name='turnier_art_datum_eindeutig')]
        verbose_name = 'Turnier'
        verbose_name_plural = 'Turniere'

    def __str__(self):
        return f'{self.get_art_display()} {self.datum:%d.%m.%Y}'

    def save(self, *args, **kwargs):
        if not self.anmeldeschluss:
            self.anmeldeschluss = datetime.datetime.combine(self.datum, ANMELDESCHLUSS_UHRZEIT, tzinfo=BERLIN)
        super().save(*args, **kwargs)

    @property
    def anmeldung_offen(self):
        return self.aktiv and timezone.now() < self.anmeldeschluss

    @classmethod
    def anlegen_nach_regel(cls, heute=None, tage=70):
        """Legt fehlende Turniere der nächsten `tage` Tage nach der Vereinsregel an.

        Vorhandene (auch abgesagte) Turniere bleiben unverändert, abgesagte werden also nicht wieder aktiv.
        """
        heute = heute or timezone.localdate(timezone=BERLIN)
        bis = heute + datetime.timedelta(days=tage)
        jahr, monat = heute.year, heute.month
        while datetime.date(jahr, monat, 1) <= bis:
            for art, n in DIENSTAG_NR.items():
                tag = n_ter_dienstag(jahr, monat, n)
                if heute <= tag <= bis and not cls.objects.filter(art=art, datum=tag).exists():
                    cls.objects.create(art=art, datum=tag)
            jahr, monat = (jahr + 1, 1) if monat == 12 else (jahr, monat + 1)


STATUS_ANGEMELDET = 'angemeldet'
STATUS_ABGEMELDET = 'abgemeldet'
STATI = [(STATUS_ANGEMELDET, 'angemeldet'), (STATUS_ABGEMELDET, 'abgemeldet')]


def geburtsdatum_normalisieren(wert):
    """'01.02.2010', '01022010', '1.2.2010' → '01022010'; ungültig → None."""
    wert = (wert or '').strip()
    teile = [t for t in wert.replace('-', '.').replace('/', '.').split('.') if t]
    try:
        if len(teile) == 3:
            tag, monat, jahr = (int(t) for t in teile)
        elif len(teile) == 1 and len(wert) == 8 and wert.isdigit():
            tag, monat, jahr = int(wert[:2]), int(wert[2:4]), int(wert[4:])
        else:
            return None
        datum = datetime.date(jahr, monat, tag)
    except ValueError:
        return None
    if not (1900 <= datum.year and datum < timezone.localdate(timezone=BERLIN)):
        return None
    return f'{datum:%d%m%Y}'


class Anmeldung(models.Model):
    turnier = models.ForeignKey(Turnier, on_delete=models.CASCADE, related_name='anmeldungen')
    vorname = models.CharField(max_length=60)
    name = models.CharField(max_length=60)
    verein = models.CharField(max_length=100, blank=True)
    wertungszahl = models.PositiveSmallIntegerField(null=True, blank=True, help_text='DWZ oder Elo')
    geburtsdatum_hash = models.CharField(
        max_length=128, help_text='Geburtsdatum (TT.MM.JJJJ) als Hash; dient als Kennwort und wird nie angezeigt.')
    status = models.CharField(max_length=20, choices=STATI, default=STATUS_ANGEMELDET)
    angelegt_am = models.DateTimeField(auto_now_add=True)
    geaendert_am = models.DateTimeField(auto_now=True)
    fehlversuche = models.PositiveSmallIntegerField(default=0)
    gesperrt_bis = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ['turnier', 'angelegt_am']
        verbose_name = 'Anmeldung'
        verbose_name_plural = 'Anmeldungen'

    def __str__(self):
        return f'{self.name}, {self.vorname} ({self.turnier})'

    def geburtsdatum_setzen(self, normalisiert):
        self.geburtsdatum_hash = make_password(normalisiert)

    def geburtsdatum_passt(self, normalisiert):
        return bool(normalisiert) and check_password(normalisiert, self.geburtsdatum_hash)

    def gesperrt(self):
        return bool(self.gesperrt_bis and timezone.now() < self.gesperrt_bis)

    def daten(self):
        """Felder für Protokoll und API (ohne Geburtsdatum)."""
        return {
            'vorname': self.vorname,
            'name': self.name,
            'verein': self.verein,
            'wertungszahl': self.wertungszahl,
            'status': self.status,
        }


AKTION_ANGEMELDET = 'angemeldet'
AKTION_GEAENDERT = 'geaendert'
AKTION_ABGEMELDET = 'abgemeldet'
AKTION_GEBURTSDATUM = 'geburtsdatum'
AKTION_GELOESCHT = 'geloescht'
AKTION_FEHLVERSUCH = 'fehlversuch'
AKTIONEN = [
    (AKTION_ANGEMELDET, 'angemeldet'),
    (AKTION_GEAENDERT, 'Daten geändert'),
    (AKTION_ABGEMELDET, 'abgemeldet'),
    (AKTION_GEBURTSDATUM, 'Geburtsdatum neu gesetzt'),
    (AKTION_GELOESCHT, 'gelöscht'),
    (AKTION_FEHLVERSUCH, 'falsches Geburtsdatum'),
]


class Protokoll(models.Model):
    """Jede Änderung an einer Anmeldung, durch Spieler oder Admin. Wird nie geändert oder gelöscht."""
    zeit = models.DateTimeField(auto_now_add=True)
    anmeldung = models.ForeignKey(Anmeldung, on_delete=models.SET_NULL, null=True, blank=True,
                                  related_name='protokoll')
    turnier = models.ForeignKey(Turnier, on_delete=models.SET_NULL, null=True, blank=True, related_name='+')
    spieler = models.CharField(max_length=130, help_text='Name zum Zeitpunkt der Aktion (bleibt nach Löschen erhalten)')
    aktion = models.CharField(max_length=20, choices=AKTIONEN)
    durch = models.CharField(max_length=150, help_text='„Spieler“ oder „Admin: <Benutzer>“')
    admin = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
                              related_name='+')
    vorher = models.JSONField(default=dict, blank=True)
    nachher = models.JSONField(default=dict, blank=True)

    class Meta:
        ordering = ['-zeit', '-id']
        verbose_name = 'Protokolleintrag'
        verbose_name_plural = 'Protokoll'

    def __str__(self):
        return f'{self.zeit:%d.%m.%Y %H:%M} {self.spieler}: {self.get_aktion_display()}'

    @classmethod
    def schreiben(cls, anmeldung, aktion, vorher=None, nachher=None, user=None):
        return cls.objects.create(
            anmeldung=anmeldung,
            turnier=anmeldung.turnier,
            spieler=f'{anmeldung.name}, {anmeldung.vorname}',
            aktion=aktion,
            durch=f'Admin: {user.get_username()}' if user else 'Spieler',
            admin=user,
            vorher=vorher or {},
            nachher=nachher or {},
        )
