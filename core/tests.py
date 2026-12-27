import os
import subprocess
import sys

from django.conf import settings
from django.test import SimpleTestCase


class SecretKeyPflichtTests(SimpleTestCase):
    """Ohne eigenen DJANGO_SECRET_KEY darf die App nur in der lokalen Entwicklung starten."""

    def lade_settings(self, modul='azureproject.production', **env):
        # Eigener Prozess, weil die Prüfung beim Import der Settings läuft. Leere Werte
        # statt fehlender, damit load_dotenv() nichts aus der lokalen .env ergänzt.
        umgebung = {k: v for k, v in os.environ.items()
                    if k not in ('DJANGO_ENV', 'WEBSITE_HOSTNAME', 'DJANGO_SETTINGS_MODULE')}
        umgebung['DJANGO_SECRET_KEY'] = ''
        umgebung.update(env)
        return subprocess.run([sys.executable, '-c', f'import {modul}'], cwd=settings.BASE_DIR,
                              env=umgebung, capture_output=True, text=True)

    def assertAbbruch(self, ergebnis):
        self.assertNotEqual(ergebnis.returncode, 0)
        self.assertIn('DJANGO_SECRET_KEY fehlt', ergebnis.stderr)

    def test_produktion_ohne_schluessel_bricht_ab(self):
        self.assertAbbruch(self.lade_settings(DJANGO_ENV='production'))

    def test_produktion_mit_standardwert_bricht_ab(self):
        self.assertAbbruch(self.lade_settings(DJANGO_ENV='production', DJANGO_SECRET_KEY='SECRET_KEY'))

    def test_azure_ohne_django_env_bricht_ab(self):
        self.assertAbbruch(self.lade_settings(WEBSITE_HOSTNAME='example.test'))

    def test_produktion_mit_schluessel_startet(self):
        ergebnis = self.lade_settings(DJANGO_ENV='production', DJANGO_SECRET_KEY='nur-fuer-den-test')
        self.assertEqual(ergebnis.returncode, 0, ergebnis.stderr)

    def test_entwicklung_ohne_schluessel_startet(self):
        ergebnis = self.lade_settings('azureproject.settings')
        self.assertEqual(ergebnis.returncode, 0, ergebnis.stderr)
