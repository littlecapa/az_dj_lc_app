from django.contrib.auth.models import User
from django.test import TestCase, override_settings
from django.urls import reverse

from .menu import ACCESS_CHECKS, SECTIONS


@override_settings(STORAGES={'staticfiles': {'BACKEND': 'django.contrib.staticfiles.storage.StaticFilesStorage'}})
class MenuTests(TestCase):
    def test_all_entries_resolve(self):
        for _, entries in SECTIONS:
            for url_name, _, _, _, access in entries:
                reverse(url_name)
                self.assertIn(access, ACCESS_CHECKS)

    def test_anonymous_sees_only_public_areas(self):
        response = self.client.get('/menue/')
        self.assertContains(response, 'href="/leisure/"')
        self.assertContains(response, 'href="/bordkasse/"')
        self.assertContains(response, 'href="/fintech/"')
        self.assertNotContains(response, 'href="/tasks/"')
        self.assertContains(response, 'Anmelden')

    def test_staff_without_rights_sees_only_public_tiles_and_admin(self):
        user = User.objects.create_user('staff', password='x', is_staff=True)
        self.client.force_login(user)
        response = self.client.get('/menue/')
        self.assertContains(response, 'href="/fintech/"')  # Kachel öffentlich, die Seite selbst nicht
        self.assertContains(response, 'href="/admin/"')
        for privat in ('/tasks/', '/monitoring/', '/mcp/', '/jira/', '/admin/turnieranmeldung/turnier/'):
            self.assertNotContains(response, f'href="{privat}"')
        self.assertNotContains(response, 'Anmelden')

    def test_superuser_sees_everything(self):
        self.client.force_login(User.objects.create_superuser('admin', password='x'))
        response = self.client.get('/menue/')
        for url in ('/tasks/', '/monitoring/', '/mcp/', '/admin/turnieranmeldung/turnier/'):
            self.assertContains(response, f'href="{url}"')


    def test_nav_menu_link_only_for_logged_in_users(self):
        for url in ('/', '/links/'):
            self.assertNotContains(self.client.get(url), 'href="/menue/"')
        self.client.force_login(User.objects.create_user('member', password='x'))
        self.assertContains(self.client.get('/links/'), 'href="/menue/"')

@override_settings(STORAGES={'staticfiles': {'BACKEND': 'django.contrib.staticfiles.storage.StaticFilesStorage'}})
class JugendschachTests(TestCase):
    def test_overview_redirects_to_new_club_homepage(self):
        from .jugendschach import NEUE_JUGENDSEITE
        response = self.client.get('/jugendschach/')
        self.assertRedirects(response, NEUE_JUGENDSEITE, fetch_redirect_response=False)
        self.assertEqual(response.status_code, 302)

    def test_training_redirects_to_new_club_homepage(self):
        from .jugendschach import NEUE_TRAININGSSEITE
        response = self.client.get('/jugendschach/training/')
        self.assertEqual(response.status_code, 302)
        self.assertRedirects(response, NEUE_TRAININGSSEITE, fetch_redirect_response=False)

    def test_listed_in_menu(self):
        self.assertContains(self.client.get('/menue/'), 'href="/jugendschach/"')


@override_settings(STORAGES={'staticfiles': {'BACKEND': 'django.contrib.staticfiles.storage.StaticFilesStorage'}})
class ScbbMonitorTests(TestCase):
    def _fake_get(self, url, **kwargs):
        import datetime
        from unittest.mock import Mock
        self.requested.append(url)
        ms = {1: 900, 2: 100, 3: 200}[self.requested.count(url)]  # erster Aufruf „kalt“
        return Mock(status_code=200 if 'live-website' in url else 503,
                    elapsed=datetime.timedelta(milliseconds=ms))

    def setUp(self):
        self.requested = []

    def test_check_api_checks_both_sites(self):
        from unittest.mock import patch
        from .models import ScbbCheck
        from .views import SCBB_TARGETS
        with patch('homepage.views.requests.get', side_effect=self._fake_get):
            data = self.client.post('/scbb/check/').json()
        self.assertEqual(set(data), {'neu', 'alt'})
        self.assertEqual(data['neu']['status_code'], 200)
        self.assertEqual(data['alt']['status_code'], 503)
        # neu: 3 Aufrufe, Median der Serverzeit 200 ms; alt: Abbruch nach dem ersten Nicht-200
        self.assertEqual((data['neu']['samples'], data['neu']['server_time_ms']), (3, 200))
        self.assertEqual((data['alt']['samples'], data['alt']['server_time_ms']), (1, 900))
        self.assertEqual(self.requested.count(SCBB_TARGETS['neu']), 3)
        self.assertEqual(self.requested.count(SCBB_TARGETS['alt']), 1)
        self.assertEqual(ScbbCheck.objects.filter(site='neu').count(), 1)
        self.assertEqual(ScbbCheck.objects.filter(site='alt').count(), 1)

    def test_check_api_throttles_per_site(self):
        from unittest.mock import patch
        with patch('homepage.views.requests.get', side_effect=self._fake_get):
            self.client.post('/scbb/check/')
            data = self.client.post('/scbb/check/').json()
        self.assertTrue(data['neu']['throttled'] and data['alt']['throttled'])
        self.assertEqual(len(self.requested), 4)

    def test_connection_error_is_recorded(self):
        from unittest.mock import patch
        import requests
        with patch('homepage.views.requests.get', side_effect=requests.ConnectionError('weg')):
            data = self.client.post('/scbb/check/').json()
        self.assertIsNone(data['neu']['status_code'])
        self.assertEqual(data['neu']['error'], 'weg')
        self.assertIsNone(data['neu']['server_time_ms'])

    def test_timeout_is_retried_once_as_cold_start(self):
        import datetime
        from unittest.mock import Mock, patch
        import requests
        from .views import SCBB_TARGETS
        calls = []

        def fake(url, **kwargs):
            calls.append(url)
            if url == SCBB_TARGETS['neu'] and calls.count(url) == 1:
                raise requests.ReadTimeout('Read timed out.')
            return Mock(status_code=200, elapsed=datetime.timedelta(milliseconds=150))

        with patch('homepage.views.requests.get', side_effect=fake):
            data = self.client.post('/scbb/check/').json()
        self.assertEqual(data['neu']['status_code'], 200)
        self.assertTrue(data['neu']['cold_start'])
        self.assertEqual(data['neu']['error'], '')
        self.assertEqual(data['neu']['samples'], 3)  # Timeout-Aufruf zählt nicht mit
        self.assertEqual(calls.count(SCBB_TARGETS['neu']), 4)
        self.assertFalse(data['alt']['cold_start'])
        response = self.client.get('/scbb/')
        self.assertContains(response, 'kalter Start')

    def test_second_timeout_is_an_error(self):
        from unittest.mock import patch
        import requests
        with patch('homepage.views.requests.get', side_effect=requests.ReadTimeout('Read timed out.')) as get:
            data = self.client.post('/scbb/check/').json()
        self.assertIsNone(data['neu']['status_code'])
        self.assertEqual(data['neu']['error'], 'Read timed out.')
        self.assertFalse(data['neu']['cold_start'])
        self.assertEqual(get.call_count, 4)  # je Seite: Timeout + eine Wiederholung

    def test_budget_stops_further_samples(self):
        import datetime
        from unittest.mock import Mock, patch
        from .views import measure_scbb_site
        clock = [0.0]

        def fake(url, **kwargs):
            clock[0] += 20  # jeder Aufruf „dauert“ 20 s
            return Mock(status_code=200, elapsed=datetime.timedelta(milliseconds=100))

        with patch('homepage.views.requests.get', side_effect=fake), \
             patch('homepage.views.time.monotonic', side_effect=lambda: clock[0]):
            result = measure_scbb_site('neu')
        self.assertEqual(result['samples'], 2)  # nach 40 s (> 25 s Budget) kein dritter Aufruf

    def test_monitor_page_shows_new_site_left_old_right(self):
        from .models import ScbbCheck
        ScbbCheck.objects.create(site='alt', status_code=503, response_time_ms=900)
        ScbbCheck.objects.create(site='neu', status_code=200, response_time_ms=250, server_time_ms=180, samples=3)
        response = self.client.get('/scbb/')
        self.assertEqual(response.status_code, 200)
        content = response.content.decode()
        self.assertLess(content.index('id="scbb-neu"'), content.index('id="scbb-alt"'))
        self.assertContains(response, 'Neue Homepage')
        self.assertContains(response, 'Alte Homepage')
        self.assertContains(response, 'https://scbb.de/')
        self.assertContains(response, 'live-website.com/')
        self.assertContains(response, 'Server: <strong>180 ms</strong>')
