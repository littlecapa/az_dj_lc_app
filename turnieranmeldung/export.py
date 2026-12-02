"""Export der Teilnehmerliste für Swiss-Chess.

VORLÄUFIG: Das genaue Importformat von Swiss-Chess (Felder, Reihenfolge, Trennzeichen, Kodierung) steht noch aus –
der Spielleiter schickt eine Beispieldatei. Bis dahin: Textdatei mit Semikolon, Kopfzeile, Windows-Kodierung
(cp1252, wie Swiss-Chess unter Windows), Name im Format „Nachname,Vorname“ wie in den Kreuztabellen des Vereins.
Nur diese Funktion anpassen, wenn das Format feststeht.
"""
import csv
import io

from .models import STATUS_ANGEMELDET

SPALTEN = ['Name', 'Nachname', 'Vorname', 'Verein', 'Wertungszahl']


def swiss_chess_export(turnier):
    puffer = io.StringIO()
    schreiber = csv.writer(puffer, delimiter=';', lineterminator='\r\n')
    schreiber.writerow(SPALTEN)
    for a in turnier.anmeldungen.filter(status=STATUS_ANGEMELDET).order_by('name', 'vorname'):
        schreiber.writerow([f'{a.name},{a.vorname}', a.name, a.vorname, a.verein,
                            a.wertungszahl if a.wertungszahl is not None else ''])
    dateiname = f'teilnehmer-{turnier.art}-{turnier.datum:%Y-%m-%d}.csv'
    return puffer.getvalue().encode('cp1252', errors='replace'), dateiname, 'text/csv; charset=windows-1252'
