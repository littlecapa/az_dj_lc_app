"""Bekannter Ausfall: Schnellschachturnier am 12.01.2027 entfällt (VM 3. Runde).

Als inaktives Turnier angelegt, damit die automatische Anlage nach Vereinsregel es nicht erzeugt.
"""
import datetime
from zoneinfo import ZoneInfo

from django.db import migrations


def anlegen(apps, schema_editor):
    Turnier = apps.get_model('turnieranmeldung', 'Turnier')
    tag = datetime.date(2027, 1, 12)
    Turnier.objects.get_or_create(
        art='schnellschach', datum=tag,
        defaults={
            'aktiv': False,
            'bemerkung': 'fällt aus (Vereinsmeisterschaft, 3. Runde)',
            'anmeldeschluss': datetime.datetime.combine(tag, datetime.time(18, 0), tzinfo=ZoneInfo('Europe/Berlin')),
        },
    )


class Migration(migrations.Migration):
    dependencies = [('turnieranmeldung', '0001_initial')]
    operations = [migrations.RunPython(anlegen, migrations.RunPython.noop)]
