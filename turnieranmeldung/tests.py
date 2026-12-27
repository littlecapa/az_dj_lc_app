import datetime
import json
from unittest import mock

from django.contrib.auth.models import User
from django.test import TestCase, override_settings
from django.utils import timezone

from .models import (BERLIN, STATUS_ABGEMELDET, STATUS_ANGEMELDET, Anmeldung, Protokoll, Turnier,
                     geburtsdatum_normalisieren, n_ter_dienstag)

VEREIN = 'https://scbonnbeuel.de'


def jetzt(jahr, monat, tag, stunde=12):
    return datetime.datetime(jahr, monat, tag, stunde, tzinfo=BERLIN)


class Basis(TestCase):
    def setUp(self):
        self.uhr = mock.patch('django.utils.timezone.now', return_value=jetzt(2026, 12, 2))
        self.uhr.start()
        self.addCleanup(self.uhr.stop)
        self.turnier = Turnier.objects.create(art='blitz', datum=datetime.date(2027, 1, 5))

    def post(self, pfad, daten, **extra):
        return self.client.post(f'/turnieranmeldung/api/{pfad}', json.dumps(daten),
                                content_type='application/json', **extra)

    def anmelden(self, **kw):
        daten = {'vorname': 'Anna', 'name': 'Muster', 'verein': 'SC Bonn Beuel', 'wertungszahl': '1500',
                 'geburtsdatum': '01.02.2010', 'einverstanden': True}
        daten.update(kw)
        return self.post(f'turniere/{self.turnier.id}/anmelden/', daten)


class HilfsfunktionenTests(TestCase):
    def test_dienstage(self):
        self.assertEqual(n_ter_dienstag(2027, 1, 1), datetime.date(2027, 1, 5))
        self.assertEqual(n_ter_dienstag(2027, 1, 2), datetime.date(2027, 1, 12))
        self.assertEqual(n_ter_dienstag(2026, 12, 1), datetime.date(2026, 12, 1))

    def test_geburtsdatum(self):
        self.assertEqual(geburtsdatum_normalisieren('01.02.2010'), '01022010')
        self.assertEqual(geburtsdatum_normalisieren('01022010'), '01022010')
        self.assertEqual(geburtsdatum_normalisieren('1.2.2010'), '01022010')
        self.assertIsNone(geburtsdatum_normalisieren('31022010'))
        self.assertIsNone(geburtsdatum_normalisieren('0102201'))
        self.assertIsNone(geburtsdatum_normalisieren('01011800'))
        self.assertIsNone(geburtsdatum_normalisieren(''))

    def test_anmeldeschluss_standard(self):
        t = Turnier.objects.create(art='blitz', datum=datetime.date(2027, 2, 2))
        self.assertEqual(timezone.localtime(t.anmeldeschluss, BERLIN), jetzt(2027, 2, 2, 18))


class TurniereTests(Basis):
    def test_regel_legt_turniere_an_und_respektiert_ausfall(self):
        # Migration 0002: Schnellschach 12.01.2027 ist abgesagt
        self.assertFalse(Turnier.objects.get(art='schnellschach', datum='2027-01-12').aktiv)
        r = self.client.get('/turnieranmeldung/api/turniere/')
        self.assertEqual(r.status_code, 200)
        daten = [(t['art'], t['datum']) for t in r.json()['turniere']]
        self.assertEqual(daten, [('blitz', '2027-01-05'), ('schnellschach', '2026-12-08')])
        # angelegt werden trotzdem alle Turniere der nächsten 70 Tage
        self.assertTrue(Turnier.objects.filter(art='schnellschach', datum='2027-02-09').exists())
        # Blitz 01.12.2026 liegt vor "heute" (02.12.) und wird nicht angelegt
        self.assertFalse(Turnier.objects.filter(datum='2026-12-01').exists())
        self.client.get('/turnieranmeldung/api/turniere/')
        self.assertEqual(Turnier.objects.filter(art='blitz', datum='2027-01-05').count(), 1)

    def test_art_filter(self):
        r = self.client.get('/turnieranmeldung/api/turniere/?art=schnellschach')
        self.assertEqual({t['art'] for t in r.json()['turniere']}, {'schnellschach'})
        self.assertEqual(self.client.get('/turnieranmeldung/api/turniere/?art=quatsch').status_code, 400)

    def test_liste_ohne_geburtsdatum_und_ohne_abgemeldete(self):
        self.anmelden()
        self.anmelden(vorname='Ben', geburtsdatum='02022010')
        a = Anmeldung.objects.get(vorname='Ben')
        a.status = STATUS_ABGEMELDET
        a.save()
        r = self.client.get('/turnieranmeldung/api/turniere/?art=blitz')
        t = r.json()['turniere'][0]
        self.assertEqual([x['vorname'] for x in t['teilnehmer']], ['Anna'])
        self.assertNotIn('2010', r.content.decode())
        self.assertNotIn('geburtsdatum', r.content.decode())


class AnmeldenTests(Basis):
    def test_anmelden(self):
        r = self.anmelden()
        self.assertEqual(r.status_code, 201)
        a = Anmeldung.objects.get()
        self.assertEqual((a.vorname, a.name, a.wertungszahl, a.status), ('Anna', 'Muster', 1500, STATUS_ANGEMELDET))
        self.assertNotIn('01022010', a.geburtsdatum_hash)
        p = Protokoll.objects.get()
        self.assertEqual((p.aktion, p.durch, p.nachher['name']), ('angemeldet', 'Spieler', 'Muster'))

    def test_pflichtfelder_und_pruefungen(self):
        self.assertEqual(self.anmelden(vorname='').json()['feld'], 'vorname')
        self.assertEqual(self.anmelden(geburtsdatum='1.13.2010').json()['feld'], 'geburtsdatum')
        self.assertEqual(self.anmelden(wertungszahl='abc').json()['feld'], 'wertungszahl')
        self.assertEqual(self.anmelden(einverstanden=False).json()['feld'], 'einverstanden')
        self.assertEqual(self.anmelden(wertungszahl='').json()['feld'], 'wertungszahl')
        self.assertEqual(self.anmelden(verein=' ').json()['feld'], 'verein')
        self.assertFalse(Anmeldung.objects.exists())
        self.assertFalse(Protokoll.objects.exclude(aktion='angemeldet').exists())

    def test_doppelt(self):
        self.anmelden()
        r = self.anmelden(vorname='anna', name='MUSTER', geburtsdatum='05052005')
        self.assertEqual(r.status_code, 409)

    def test_nach_anmeldeschluss(self):
        self.turnier.anmeldeschluss = jetzt(2026, 12, 1)
        self.turnier.save()
        self.assertEqual(self.anmelden().status_code, 403)

    def test_abgesagtes_turnier(self):
        self.turnier.aktiv = False
        self.turnier.save()
        self.assertEqual(self.anmelden().status_code, 404)

    def test_nur_post(self):
        self.assertEqual(self.client.get(f'/turnieranmeldung/api/turniere/{self.turnier.id}/anmelden/').status_code, 405)


class AendernAbmeldenTests(Basis):
    def setUp(self):
        super().setUp()
        self.anmelden()
        self.a = Anmeldung.objects.get()

    def test_aendern(self):
        r = self.post(f'anmeldungen/{self.a.id}/aendern/', {
            'geburtsdatum': '01.02.2010', 'vorname': 'Anna', 'name': 'Muster', 'verein': 'SV Beuel',
            'wertungszahl': 1600})
        self.assertEqual(r.status_code, 200)
        self.a.refresh_from_db()
        self.assertEqual((self.a.verein, self.a.wertungszahl), ('SV Beuel', 1600))
        p = Protokoll.objects.filter(aktion='geaendert').get()
        self.assertEqual((p.vorher['verein'], p.nachher['verein']), ('SC Bonn Beuel', 'SV Beuel'))

    def test_aendern_ohne_unterschied_kein_protokoll(self):
        self.post(f'anmeldungen/{self.a.id}/aendern/', {
            'geburtsdatum': '01022010', 'vorname': 'Anna', 'name': 'Muster', 'verein': 'SC Bonn Beuel',
            'wertungszahl': '1500'})
        self.assertFalse(Protokoll.objects.filter(aktion='geaendert').exists())

    def test_falsches_geburtsdatum_und_sperre(self):
        for _ in range(4):
            r = self.post(f'anmeldungen/{self.a.id}/abmelden/', {'geburtsdatum': '02022010'})
            self.assertEqual(r.status_code, 403)
        r = self.post(f'anmeldungen/{self.a.id}/abmelden/', {'geburtsdatum': '02022010'})
        self.assertEqual(r.status_code, 403)
        # jetzt gesperrt – auch das richtige Datum hilft nicht
        r = self.post(f'anmeldungen/{self.a.id}/abmelden/', {'geburtsdatum': '01022010'})
        self.assertEqual(r.status_code, 429)
        self.assertEqual(Protokoll.objects.filter(aktion='fehlversuch').count(), 5)
        self.a.refresh_from_db()
        self.assertEqual(self.a.status, STATUS_ANGEMELDET)
        # nach 15 Minuten wieder möglich
        with mock.patch('django.utils.timezone.now', return_value=jetzt(2026, 12, 2) + datetime.timedelta(minutes=16)):
            r = self.post(f'anmeldungen/{self.a.id}/abmelden/', {'geburtsdatum': '01022010'})
        self.assertEqual(r.status_code, 200)

    def test_abmelden(self):
        r = self.post(f'anmeldungen/{self.a.id}/abmelden/', {'geburtsdatum': '01022010'})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json()['turnier']['teilnehmer'], [])
        self.a.refresh_from_db()
        self.assertEqual(self.a.status, STATUS_ABGEMELDET)
        self.assertTrue(Protokoll.objects.filter(aktion='abgemeldet', durch='Spieler').exists())
        # abgemeldet: weitere Aktionen gehen nicht, neu anmelden schon
        self.assertEqual(self.post(f'anmeldungen/{self.a.id}/abmelden/', {'geburtsdatum': '01022010'}).status_code, 404)
        self.assertEqual(self.anmelden().status_code, 201)

    def test_nach_anmeldeschluss_keine_aenderung(self):
        self.turnier.anmeldeschluss = jetzt(2026, 12, 1)
        self.turnier.save()
        r = self.post(f'anmeldungen/{self.a.id}/abmelden/', {'geburtsdatum': '01022010'})
        self.assertEqual(r.status_code, 403)


class CorsTests(Basis):
    def test_vereinsseite_darf_api(self):
        r = self.client.options('/turnieranmeldung/api/turniere/', HTTP_ORIGIN=VEREIN,
                                HTTP_ACCESS_CONTROL_REQUEST_METHOD='POST',
                                HTTP_ACCESS_CONTROL_REQUEST_HEADERS='content-type')
        self.assertEqual(r.headers.get('Access-Control-Allow-Origin'), VEREIN)
        for origin in ('https://www.scbonnbeuel.de', 'https://scbb.de'):
            r = self.client.get('/turnieranmeldung/api/turniere/', HTTP_ORIGIN=origin)
            self.assertEqual(r.headers.get('Access-Control-Allow-Origin'), origin)

    def test_produktion_hat_cors_middleware(self):
        # production.py setzt MIDDLEWARE neu – ohne CorsMiddleware gäbe es live keine CORS-Header
        from azureproject import production
        self.assertEqual(production.MIDDLEWARE[0], 'corsheaders.middleware.CorsMiddleware')

    def test_vereinsseite_nur_fuer_api(self):
        r = self.client.get('/menue/', HTTP_ORIGIN=VEREIN)
        self.assertNotIn('Access-Control-Allow-Origin', r.headers)

    def test_fremde_seite_nicht(self):
        r = self.client.get('/turnieranmeldung/api/turniere/', HTTP_ORIGIN='https://example.com')
        self.assertNotIn('Access-Control-Allow-Origin', r.headers)

    def test_post_ohne_csrf(self):
        client = self.client_class(enforce_csrf_checks=True)
        r = client.post(f'/turnieranmeldung/api/turniere/{self.turnier.id}/anmelden/', json.dumps({
            'vorname': 'A', 'name': 'B', 'verein': 'C', 'wertungszahl': 1400, 'geburtsdatum': '01022010', 'einverstanden': True}),
            content_type='application/json', HTTP_ORIGIN=VEREIN)
        self.assertEqual(r.status_code, 201)


class AdminUndExportTests(Basis):
    def setUp(self):
        super().setUp()
        self.anmelden()
        self.anmelden(vorname='Jörg', name='Älter', verein='SV "Turm" Beuel', wertungszahl='1400',
                      geburtsdatum='03031960')
        self.admin = User.objects.create_superuser('spielleiter', password='pw')

    def test_export_nur_staff(self):
        url = f'/turnieranmeldung/turnier/{self.turnier.id}/export/'
        self.assertEqual(self.client.get(url).status_code, 302)
        self.client.force_login(self.admin)
        r = self.client.get(url)
        self.assertEqual(r.status_code, 200)
        self.assertIn('.lst"', r['Content-Disposition'])
        text = r.content.decode('cp850')
        leer = ';""' * 16
        self.assertEqual(text, '"Muster,Anna";"SC Bonn Beuel";"";"";"1500"' + leer + '\r\n'
                               '"Älter,Jörg";"SV \'Turm\' Beuel";"";"";"1400"' + leer + '\r\n')
        self.assertEqual(text.splitlines()[0].count(';'), 20)
        self.assertNotIn('1960', text)

    def test_admin_aenderung_wird_protokolliert(self):
        self.client.force_login(self.admin)
        a = Anmeldung.objects.get(vorname='Anna')
        r = self.client.post(f'/admin/turnieranmeldung/anmeldung/{a.id}/change/', {
            'turnier': self.turnier.id, 'vorname': 'Anna', 'name': 'Muster', 'verein': 'SC Bonn Beuel',
            'wertungszahl': '1555', 'status': 'angemeldet', 'geburtsdatum_neu': '04042010'})
        self.assertEqual(r.status_code, 302)
        self.assertTrue(Protokoll.objects.filter(aktion='geaendert', durch='Admin: spielleiter').exists())
        self.assertTrue(Protokoll.objects.filter(aktion='geburtsdatum').exists())
        a.refresh_from_db()
        self.assertTrue(a.geburtsdatum_passt('04042010'))

    def test_admin_loeschen_wird_protokolliert(self):
        self.client.force_login(self.admin)
        a = Anmeldung.objects.get(vorname='Anna')
        self.client.post(f'/admin/turnieranmeldung/anmeldung/{a.id}/delete/', {'post': 'yes'})
        p = Protokoll.objects.get(aktion='geloescht')
        self.assertEqual((p.spieler, p.anmeldung), ('Muster, Anna', None))

    def test_admin_seiten(self):
        self.client.force_login(self.admin)
        for url in ('/admin/turnieranmeldung/turnier/', f'/admin/turnieranmeldung/turnier/{self.turnier.id}/change/',
                    '/admin/turnieranmeldung/anmeldung/', '/admin/turnieranmeldung/anmeldung/add/',
                    '/admin/turnieranmeldung/protokoll/'):
            self.assertEqual(self.client.get(url).status_code, 200, url)


class TurnierleitungTests(Basis):
    """Das Staff-Konto der Turnierleitung (Migration 0003) sieht nur die Turnieranmeldung und die öffentlichen Seiten."""

    def setUp(self):
        super().setUp()
        self.anmelden()
        self.user = User.objects.get(username='Basilius')
        self.client.force_login(self.user)

    def test_konto_aus_migration(self):
        self.assertTrue(self.user.is_staff)
        self.assertFalse(self.user.is_superuser)
        self.assertFalse(self.user.has_usable_password())
        self.assertEqual(list(self.user.groups.values_list('name', flat=True)), ['Turnierleitung'])

    def test_turnieranmeldung_voll_bedienbar(self):
        a = Anmeldung.objects.get(vorname='Anna')
        for url in ('/admin/', '/admin/turnieranmeldung/turnier/', f'/admin/turnieranmeldung/turnier/{self.turnier.id}/change/',
                    '/admin/turnieranmeldung/anmeldung/', '/admin/turnieranmeldung/anmeldung/add/',
                    f'/admin/turnieranmeldung/anmeldung/{a.id}/delete/', '/admin/turnieranmeldung/protokoll/',
                    f'/turnieranmeldung/turnier/{self.turnier.id}/export/', '/admin/password_change/'):
            self.assertEqual(self.client.get(url).status_code, 200, url)
        r = self.client.post(f'/admin/turnieranmeldung/anmeldung/{a.id}/change/', {
            'turnier': self.turnier.id, 'vorname': 'Anna', 'name': 'Muster', 'verein': 'SC Bonn Beuel',
            'wertungszahl': '1600', 'status': 'angemeldet'})
        self.assertEqual(r.status_code, 302)
        self.assertTrue(Protokoll.objects.filter(aktion='geaendert', durch='Admin: Basilius').exists())

    def test_andere_admin_bereiche_gesperrt(self):
        for url in ('/admin/auth/user/', '/admin/auth/group/', '/admin/fintech/', '/admin/leisure/', '/admin/tasks/'):
            self.assertIn(self.client.get(url).status_code, (403, 404), url)
        index = self.client.get('/admin/').content.decode()
        self.assertIn('/admin/turnieranmeldung/', index)
        self.assertNotIn('/admin/fintech/', index)
        self.assertNotIn('/admin/auth/', index)

    def test_private_bereiche_gesperrt(self):
        for url in ('/fintech/', '/fintech/backup/', '/fintech/api/news', '/tasks/', '/mcp/', '/mcp/scalable/',
                    '/jira/', '/telegram/', '/api-overview/', '/leisure/new_events', '/monitoring/', '/health/bp/',
                    '/health/bp/export/', '/rezepte/import/'):
            r = self.client.get(url)
            if r.status_code == 302:
                self.assertIn('/login/', r['Location'], url)
            else:
                self.assertIn(r.status_code, (401, 403, 404), url)

    def test_menue_zeigt_turnieranmeldung(self):
        r = self.client.get('/menue/')
        self.assertContains(r, 'href="/admin/turnieranmeldung/turnier/"')
        self.assertNotContains(r, 'href="/tasks/"')
        self.assertNotContains(r, 'href="/mcp/"')
