"""REST-API der Turnieranmeldung (für das Widget auf der Vereins-Homepage) und Export für den Admin.

Öffentlich, ohne Login: Spieler identifizieren sich bei Änderung/Abmeldung mit ihrem Geburtsdatum (TT.MM.JJJJ).
Nach MAX_FEHLVERSUCHE falschen Eingaben ist die Anmeldung für SPERRE gesperrt.
CSRF ist für die API aus: sie nutzt keine Cookies, der Aufruf kommt per CORS von der Vereinsdomain.
"""
import json

from django.contrib.auth.decorators import permission_required
from django.db import transaction
from django.http import HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404
from django.utils import timezone
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_GET, require_POST

from .export import swiss_chess_export
from .models import (AKTION_ABGEMELDET, AKTION_ANGEMELDET, AKTION_FEHLVERSUCH, AKTION_GEAENDERT, ARTEN, BERLIN,
                     MAX_FEHLVERSUCHE, SPERRE, STATUS_ABGEMELDET, STATUS_ANGEMELDET, Anmeldung, Protokoll, Turnier,
                     geburtsdatum_normalisieren)

ANZAHL_TURNIERE = 1  # so viele kommende Turniere je Art zeigt das Widget


class ApiFehler(Exception):
    def __init__(self, meldung, status=400, feld=None):
        super().__init__(meldung)
        self.status = status
        self.feld = feld


def api(view):
    """JSON-Body lesen, ApiFehler als {"fehler": …} mit Status zurückgeben."""
    def wrapper(request, *args, **kwargs):
        try:
            daten = json.loads(request.body or b'{}') if request.method == 'POST' else {}
            if not isinstance(daten, dict):
                raise ApiFehler('Ungültige Anfrage.')
            return view(request, daten, *args, **kwargs)
        except json.JSONDecodeError:
            return JsonResponse({'fehler': 'Ungültige Anfrage.'}, status=400)
        except ApiFehler as e:
            antwort = {'fehler': str(e)}
            if e.feld:
                antwort['feld'] = e.feld
            return JsonResponse(antwort, status=e.status)
    wrapper.__name__ = view.__name__
    return csrf_exempt(wrapper)


def _text(daten, feld, max_len, pflicht=True, bezeichnung=None):
    wert = ' '.join(str(daten.get(feld) or '').split())
    if pflicht and not wert:
        raise ApiFehler(f'Bitte {bezeichnung or feld} angeben.', feld=feld)
    if len(wert) > max_len:
        raise ApiFehler(f'{bezeichnung or feld} ist zu lang (max. {max_len} Zeichen).', feld=feld)
    return wert


def _wertungszahl(daten):
    wert = str(daten.get('wertungszahl') or '').strip()
    if not wert:
        raise ApiFehler('Bitte die Wertungszahl angeben (ohne DWZ/Elo: 1000).', feld='wertungszahl')
    if not wert.isdigit() or not 100 <= int(wert) <= 3000:
        raise ApiFehler('Die Wertungszahl muss zwischen 100 und 3000 liegen.', feld='wertungszahl')
    return int(wert)


def _spielerdaten(daten):
    """Alle Felder sind Pflicht (Vorgabe Spielleiter)."""
    return {
        'vorname': _text(daten, 'vorname', 60, bezeichnung='Vorname'),
        'name': _text(daten, 'name', 60, bezeichnung='Name'),
        'verein': _text(daten, 'verein', 100, bezeichnung='Verein'),
        'wertungszahl': _wertungszahl(daten),
    }


def _geburtsdatum(daten):
    wert = geburtsdatum_normalisieren(daten.get('geburtsdatum'))
    if not wert:
        raise ApiFehler('Bitte das Geburtsdatum als TT.MM.JJJJ angeben, z. B. 01.02.2010.', feld='geburtsdatum')
    return wert


def _doppelt(turnier, vorname, name, ausser=None):
    qs = turnier.anmeldungen.filter(status=STATUS_ANGEMELDET, vorname__iexact=vorname, name__iexact=name)
    if ausser:
        qs = qs.exclude(pk=ausser.pk)
    return qs.exists()


def _turnier_json(turnier):
    teilnehmer = [
        {'id': a.id, 'vorname': a.vorname, 'name': a.name, 'verein': a.verein, 'wertungszahl': a.wertungszahl}
        for a in turnier.anmeldungen.filter(status=STATUS_ANGEMELDET).order_by('angelegt_am', 'id')
    ]
    return {
        'id': turnier.id,
        'art': turnier.art,
        'art_text': turnier.get_art_display(),
        'datum': turnier.datum.isoformat(),
        'beginn': turnier.beginn.strftime('%H:%M'),
        'anmeldeschluss': timezone.localtime(turnier.anmeldeschluss, BERLIN).isoformat(),
        'offen': turnier.anmeldung_offen,
        'bemerkung': turnier.bemerkung,
        'teilnehmer': teilnehmer,
    }


def _anmeldung_pruefen(request, daten, pk):
    """Anmeldung laden, Turnier offen? Geburtsdatum richtig? Zählt Fehlversuche und sperrt."""
    with transaction.atomic():
        anmeldung = get_object_or_404(Anmeldung.objects.select_for_update().select_related('turnier'),
                                      pk=pk, status=STATUS_ANGEMELDET)
        if not anmeldung.turnier.anmeldung_offen:
            raise ApiFehler('Die Online-Anmeldung für dieses Turnier ist geschlossen.', status=403)
        if anmeldung.gesperrt():
            raise ApiFehler('Zu viele falsche Eingaben. Bitte später noch einmal versuchen.', status=429)
        geburtsdatum = geburtsdatum_normalisieren(daten.get('geburtsdatum'))
        if not anmeldung.geburtsdatum_passt(geburtsdatum):
            anmeldung.fehlversuche += 1
            if anmeldung.fehlversuche >= MAX_FEHLVERSUCHE:
                anmeldung.gesperrt_bis = timezone.now() + SPERRE
                anmeldung.fehlversuche = 0
            anmeldung.save(update_fields=['fehlversuche', 'gesperrt_bis'])
            Protokoll.schreiben(anmeldung, AKTION_FEHLVERSUCH)
            fehler = ApiFehler('Das Geburtsdatum passt nicht zu dieser Anmeldung.', status=403, feld='geburtsdatum')
        else:
            fehler = None
            if anmeldung.fehlversuche:
                anmeldung.fehlversuche = 0
                anmeldung.save(update_fields=['fehlversuche'])
    if fehler:  # außerhalb der Transaktion, damit der Fehlversuch gespeichert bleibt
        raise fehler
    return anmeldung


# ------------------------------------------------------------------ API

@require_GET
@api
def turniere(request, daten):
    """GET /turnieranmeldung/api/turniere/?art=blitz — die nächsten Turniere mit Teilnehmerliste."""
    art = request.GET.get('art', '')
    if art and art not in dict(ARTEN):
        raise ApiFehler('Unbekannte Turnierart.')
    Turnier.anlegen_nach_regel()
    heute = timezone.localdate(timezone=BERLIN)
    qs = Turnier.objects.filter(aktiv=True, datum__gte=heute)
    arten = [art] if art else [a for a, _ in ARTEN]
    liste = []
    for a in arten:
        liste += [_turnier_json(t) for t in qs.filter(art=a).order_by('datum')[:ANZAHL_TURNIERE]]
    return JsonResponse({'turniere': liste})


@require_POST
@api
def anmelden(request, daten, pk):
    """POST /turnieranmeldung/api/turniere/<id>/anmelden/"""
    turnier = get_object_or_404(Turnier, pk=pk, aktiv=True)
    if not turnier.anmeldung_offen:
        raise ApiFehler('Die Online-Anmeldung für dieses Turnier ist geschlossen.', status=403)
    felder = _spielerdaten(daten)
    geburtsdatum = _geburtsdatum(daten)
    if not daten.get('einverstanden'):
        raise ApiFehler('Bitte zustimmen, dass dein Name in der Teilnehmerliste erscheint.', feld='einverstanden')
    with transaction.atomic():
        if _doppelt(turnier, felder['vorname'], felder['name']):
            raise ApiFehler(f'{felder["vorname"]} {felder["name"]} ist bereits angemeldet.', status=409)
        anmeldung = Anmeldung(turnier=turnier, **felder)
        anmeldung.geburtsdatum_setzen(geburtsdatum)
        anmeldung.save()
        Protokoll.schreiben(anmeldung, AKTION_ANGEMELDET, nachher=anmeldung.daten())
    return JsonResponse({'meldung': f'{anmeldung.vorname} {anmeldung.name} ist angemeldet.',
                         'turnier': _turnier_json(turnier)}, status=201)


@require_POST
@api
def aendern(request, daten, pk):
    """POST /turnieranmeldung/api/anmeldungen/<id>/aendern/ — Daten ändern (Geburtsdatum als Kennwort)."""
    anmeldung = _anmeldung_pruefen(request, daten, pk)
    felder = _spielerdaten(daten)
    with transaction.atomic():
        if _doppelt(anmeldung.turnier, felder['vorname'], felder['name'], ausser=anmeldung):
            raise ApiFehler(f'{felder["vorname"]} {felder["name"]} ist bereits angemeldet.', status=409)
        vorher = anmeldung.daten()
        for k, v in felder.items():
            setattr(anmeldung, k, v)
        if anmeldung.daten() != vorher:
            anmeldung.save()
            Protokoll.schreiben(anmeldung, AKTION_GEAENDERT, vorher=vorher, nachher=anmeldung.daten())
    return JsonResponse({'meldung': 'Die Daten sind gespeichert.', 'turnier': _turnier_json(anmeldung.turnier)})


@require_POST
@api
def abmelden(request, daten, pk):
    """POST /turnieranmeldung/api/anmeldungen/<id>/abmelden/ — Abmeldung (bleibt im Protokoll erhalten)."""
    anmeldung = _anmeldung_pruefen(request, daten, pk)
    vorher = anmeldung.daten()
    anmeldung.status = STATUS_ABGEMELDET
    anmeldung.save()
    Protokoll.schreiben(anmeldung, AKTION_ABGEMELDET, vorher=vorher, nachher=anmeldung.daten())
    return JsonResponse({'meldung': f'{anmeldung.vorname} {anmeldung.name} ist abgemeldet.',
                         'turnier': _turnier_json(anmeldung.turnier)})


# ------------------------------------------------------------------ Export (Turnierleitung und Superuser)

@permission_required('turnieranmeldung.view_turnier', login_url='admin:login')
@require_GET
def export(request, pk):
    """GET /turnieranmeldung/turnier/<id>/export/ — Teilnehmerliste für Swiss-Chess."""
    turnier = get_object_or_404(Turnier, pk=pk)
    inhalt, dateiname, content_type = swiss_chess_export(turnier)
    antwort = HttpResponse(inhalt, content_type=content_type)
    antwort['Content-Disposition'] = f'attachment; filename="{dateiname}"'
    return antwort
