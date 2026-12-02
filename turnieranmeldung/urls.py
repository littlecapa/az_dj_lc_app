from django.urls import path

from . import views

app_name = 'turnieranmeldung'

urlpatterns = [
    path('api/turniere/', views.turniere, name='api_turniere'),
    path('api/turniere/<int:pk>/anmelden/', views.anmelden, name='api_anmelden'),
    path('api/anmeldungen/<int:pk>/aendern/', views.aendern, name='api_aendern'),
    path('api/anmeldungen/<int:pk>/abmelden/', views.abmelden, name='api_abmelden'),
    path('turnier/<int:pk>/export/', views.export, name='export'),
]
