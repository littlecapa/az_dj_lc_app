from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('homepage', '0016_scbbcheck_server_time'),
    ]

    operations = [
        migrations.AddField(
            model_name='scbbcheck',
            name='cold_start',
            field=models.BooleanField(default=False, help_text='Ein Aufruf lief in den Timeout, die Wiederholung klappte (kalter Start bei IONOS).'),
        ),
    ]
