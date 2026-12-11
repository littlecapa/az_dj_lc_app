from django.db import models
from django.utils import timezone


class ConnectorCheck(models.Model):
    """Ergebnis einer Connector-Prüfung, gemeldet von Claude Cowork (cowork/services.py)."""

    class Status(models.TextChoices):
        OK = 'ok', 'OK'
        ERROR = 'error', 'Fehler'

    connector = models.CharField('Connector', max_length=100)
    status = models.CharField('Ergebnis', max_length=10, choices=Status.choices)
    info = models.TextField('Info', blank=True)
    checked_at = models.DateTimeField('Geprüft am', default=timezone.now)
    alert_sent = models.BooleanField('Telegram gesendet', default=False)

    class Meta:
        ordering = ['-checked_at', '-id']
        verbose_name = 'Connector-Prüfung'
        verbose_name_plural = 'Connector-Prüfungen'
        indexes = [models.Index(fields=['connector', '-checked_at'], name='cowork_check_conn_time')]

    def __str__(self):
        return f'{self.connector}: {self.get_status_display()} ({self.checked_at:%d.%m.%Y %H:%M})'


class WorkLog(models.Model):
    """Protokoll der täglichen Arbeit von Claude Cowork."""

    class Status(models.TextChoices):
        OK = 'ok', 'OK'
        PARTIAL = 'partial', 'Teilweise'
        ERROR = 'error', 'Fehler'

    title = models.CharField('Was', max_length=200)
    status = models.CharField('Ergebnis', max_length=10, choices=Status.choices, default=Status.OK)
    info = models.TextField('Info', blank=True)
    logged_at = models.DateTimeField('Wann', default=timezone.now)

    class Meta:
        ordering = ['-logged_at', '-id']
        verbose_name = 'Arbeitsprotokoll-Eintrag'
        verbose_name_plural = 'Arbeitsprotokoll'
        indexes = [models.Index(fields=['-logged_at'], name='cowork_work_time')]

    def __str__(self):
        return f'{self.title}: {self.get_status_display()} ({self.logged_at:%d.%m.%Y %H:%M})'
