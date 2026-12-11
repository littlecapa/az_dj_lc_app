from django.urls import path

from . import views
from .mcp_server import CoworkMcpView

app_name = 'cowork'

urlpatterns = [
    path('', views.index, name='index'),
    path('api/checks', views.api_checks, name='api-checks'),
    path('api/worklog', views.api_worklog, name='api-worklog'),
    path('mcp', CoworkMcpView.as_view(), name='mcp'),
]
