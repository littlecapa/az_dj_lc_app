from django.db import migrations

NAME = '52-Wochen-Hoch/Tief aktualisieren'
PROMPT = (
    'Holt fehlende oder abgelaufene 52-Wochen-Hochs/-Tiefs (Yahoo, Fallback Comdirect) für alle Assets mit '
    'Bestand oder auf einer Watchlist (python manage.py update_week52 [--percent X]). Läuft per cron-job.org über '
    'POST /fintech/trigger/api/update_week52/?percent=X.'
)


def seed(apps, schema_editor):
    Task = apps.get_model('tasks', 'Task')
    Task.objects.get_or_create(name=NAME, defaults={
        'executor': 'server', 'command': 'update_week52', 'interval_hours': 24, 'run_days': '01234',
        'prompt': PROMPT})


def unseed(apps, schema_editor):
    apps.get_model('tasks', 'Task').objects.filter(name=NAME, command='update_week52').delete()


class Migration(migrations.Migration):

    dependencies = [
        ('tasks', '0009_round_robin_mark'),
    ]

    operations = [
        migrations.RunPython(seed, unseed),
    ]
