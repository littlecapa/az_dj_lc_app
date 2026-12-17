from decimal import Decimal

from django.db import migrations, models

# Daimler Truck kam als Spin-off von Daimler mit Kaufkurs 0 ins Depot — eine
# Gesamtperformance lässt sich daraus nicht berechnen. Auf Wunsch fest 50 %.
DAIMLER_TRUCK = "DE000DTR0CK8"


def forwards(apps, schema_editor):
    Holdings = apps.get_model("fintech", "Holdings")
    n = Holdings.objects.filter(asset_id=DAIMLER_TRUCK).update(fixed_total_perc=Decimal("50"))
    print(f"[fixed-total-perc] Daimler Truck: {n} Bestand/Bestände auf 50 % gesetzt.")


def backwards(apps, schema_editor):
    pass  # Feld wird beim Zurückrollen ohnehin entfernt


class Migration(migrations.Migration):

    dependencies = [
        ("fintech", "0062_alphabet_yahoo_symbol"),
    ]

    operations = [
        migrations.AddField(
            model_name="holdings",
            name="fixed_total_perc",
            field=models.DecimalField(
                blank=True, decimal_places=2, max_digits=8, null=True,
                verbose_name="Feste Gesamtperformance %",
                help_text=(
                    "Optional: Gesamtperformance in % auf /fintech/winner/ fest vorgeben, "
                    "unabhängig vom Kurs (z. B. Spin-off mit Kaufkurs 0 wie Daimler Truck). "
                    "Leer = aus Kurs und Durchschnittspreis berechnen."
                ),
            ),
        ),
        migrations.RunPython(forwards, backwards),
    ]
