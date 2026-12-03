"""Zugriff auf private Bereiche: nur der Superuser (Inhaber der Seite).

„Staff“ allein reicht bewusst nicht: Staff-Konten wie die Turnierleitung dürfen nur ihre Modelle
im Django-Admin sehen (Rechte über Gruppen), aber nicht Fintech, Tasks, MCP usw.
"""
from django.contrib.auth.decorators import user_passes_test
from django.contrib.auth.mixins import UserPassesTestMixin


def is_owner(user):
    return bool(user and user.is_active and user.is_superuser)


# Wie staff_member_required: nicht berechtigt → Admin-Anmeldung (mit ?next=).
superuser_required = user_passes_test(is_owner, login_url='admin:login')


class SuperuserRequiredMixin(UserPassesTestMixin):
    login_url = 'admin:login'
    raise_exception = False

    def test_func(self):
        return is_owner(self.request.user)



def has_bearer_token(request, key_setting):
    """True, wenn der Header "Authorization: Bearer <Key>" dem Setting *key_setting* entspricht.

    Für maschinelle Aufrufe ohne Session (z. B. fintech/triggers.py). Ist das Setting leer oder nicht
    gesetzt, wird alles abgelehnt. Vergleich in konstanter Zeit.
    """
    import hmac
    from django.conf import settings

    expected = getattr(settings, key_setting, None)
    auth = request.headers.get('Authorization', '')
    if not expected or not auth.startswith('Bearer '):
        return False
    return hmac.compare_digest(auth[len('Bearer '):].strip().encode(), expected.encode())
