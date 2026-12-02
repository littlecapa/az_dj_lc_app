"""Export der Teilnehmerliste für Swiss-Chess.

Format laut Swiss-Chess-Handbuch „Datenformate Text Ein-/Ausgabe“
(https://www.swiss-chess.de/manual_en/html_xtxdatenformatetextinout.html), Teilnehmerdaten als Text (LST):
jede Zeile ein Spieler, 21 Felder in Anführungszeichen, getrennt durch Semikolon, leere Felder als "",
keine Kopfzeile, Reihenfolge wie die Anmeldeliste (Swiss-Chess sortiert selbst),
Zeichensatz ASCII/MS-DOS (hier cp850, damit Umlaute stimmen).

Feldreihenfolge: Name (32, „Nachname,Vorname“) ; Verein (32) ; Land (3) ; Elo (4) ; nat. Wertungszahl (4) ;
FIDE-Titel (3) ; Geburtsdatum (10) ; PID ; FIDE-ID ; Spieler-Kennung ; Attribut ; Auswahlzeichen ; Verband ;
ZPS-Verein ; ZPS-Spieler ; Info 1–4 ; Startnummer ; Ranglistennummer.

Die Wertungszahl der Anmeldung geht in die nationale Wertungszahl (DWZ). Das Geburtsdatum bleibt leer:
es ist nur als Hash gespeichert (Kennwort der Anmeldung).

JSON für die Teilnehmerliste: Swiss-Chess legt beim Export zwar neben der LST eine JSON-Datei an, das Handbuch
dokumentiert JSON aber nur für Paarungen. Die Schlüssel der Teilnehmer-JSON sind unbekannt; dafür braucht es
eine Beispieldatei aus Swiss-Chess. Die LST importiert Swiss-Chess direkt.
"""
from .models import STATUS_ANGEMELDET

ANZAHL_FELDER = 21
KODIERUNG = 'cp850'


def _feld(wert, max_len):
    text = ' '.join(str(wert if wert is not None else '').split())[:max_len]
    return '"' + text.replace('"', "'") + '"'


def zeile(anmeldung):
    felder = [
        _feld(f'{anmeldung.name},{anmeldung.vorname}', 32),
        _feld(anmeldung.verein, 32),
        _feld('', 3),                      # Land
        _feld('', 4),                      # Elo
        _feld(anmeldung.wertungszahl, 4),  # nationale Wertungszahl (DWZ)
    ] + [_feld('', 1)] * (ANZAHL_FELDER - 5)
    return ';'.join(felder)


def swiss_chess_export(turnier):
    zeilen = [zeile(a) for a in turnier.anmeldungen.filter(status=STATUS_ANGEMELDET).order_by('angelegt_am', 'id')]
    inhalt = ''.join(z + '\r\n' for z in zeilen)
    dateiname = f'teilnehmer-{turnier.art}-{turnier.datum:%Y-%m-%d}.lst'
    return inhalt.encode(KODIERUNG, errors='replace'), dateiname, 'text/plain; charset=cp850'
