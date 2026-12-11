from django.contrib import admin

from .models import ConnectorCheck, WorkLog


class LogAdmin(admin.ModelAdmin):
    """Protokolle kommen nur über die API: ansehen und aufräumen ja, anlegen und ändern nein."""

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False


@admin.register(ConnectorCheck)
class ConnectorCheckAdmin(LogAdmin):
    list_display = ('checked_at', 'connector', 'status', 'info', 'alert_sent')
    list_filter = ('status', 'connector')
    search_fields = ('connector', 'info')
    date_hierarchy = 'checked_at'


@admin.register(WorkLog)
class WorkLogAdmin(LogAdmin):
    list_display = ('logged_at', 'title', 'status', 'info')
    list_filter = ('status',)
    search_fields = ('title', 'info')
    date_hierarchy = 'logged_at'
