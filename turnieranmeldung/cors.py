"""CORS-Freigabe für die Anmelde-API: nur die Vereins-Homepage darf sie aus dem Browser aufrufen.

Die globale Liste CORS_ALLOWED_ORIGINS bleibt unverändert; die Vereinsdomains gelten nur für /turnieranmeldung/api/.
"""
from django.conf import settings

API_PREFIX = '/turnieranmeldung/api/'


def vereinsseite_darf(sender, request, **kwargs):
    origin = request.headers.get('Origin', '')
    return request.path.startswith(API_PREFIX) and origin in getattr(settings, 'SCBB_ANMELDUNG_ORIGINS', [])
