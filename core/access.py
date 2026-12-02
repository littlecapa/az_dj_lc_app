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

