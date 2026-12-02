"""Gruppe „Turnierleitung“ (alle Rechte auf die Turnieranmeldung) und das Staff-Konto Basilius.

Das Konto bekommt KEIN nutzbares Passwort und keine E-Mail-Adresse (Repo ist öffentlich):
beides setzt der Inhaber im Admin (Benutzer → Basilius → „Passwort festlegen“).
"""
from django.contrib.auth.hashers import make_password
from django.contrib.auth.management import create_permissions
from django.db import migrations

GRUPPE = 'Turnierleitung'
BENUTZER = 'Basilius'
MODELLE = ('turnier', 'anmeldung', 'protokoll')


def anlegen(apps, schema_editor):
    for app_config in apps.get_app_configs():  # Rechte existieren sonst erst nach post_migrate
        app_config.models_module = True
        create_permissions(app_config, apps=apps, verbosity=0)
        app_config.models_module = None
    Group = apps.get_model('auth', 'Group')
    Permission = apps.get_model('auth', 'Permission')
    User = apps.get_model('auth', 'User')
    gruppe, _ = Group.objects.get_or_create(name=GRUPPE)
    gruppe.permissions.set(Permission.objects.filter(content_type__app_label='turnieranmeldung',
                                                     content_type__model__in=MODELLE))
    user, neu = User.objects.get_or_create(username=BENUTZER, defaults={
        'is_staff': True, 'is_superuser': False, 'password': make_password(None)})
    if not neu and user.is_superuser:
        return  # vorhandenes Superuser-Konto nicht anfassen
    user.is_staff = True
    user.save()
    user.groups.add(gruppe)


def entfernen(apps, schema_editor):
    apps.get_model('auth', 'User').objects.filter(username=BENUTZER, is_superuser=False).delete()
    apps.get_model('auth', 'Group').objects.filter(name=GRUPPE).delete()


class Migration(migrations.Migration):
    dependencies = [
        ('turnieranmeldung', '0002_ausfall_schnellschach_2027_01'),
        ('auth', '0012_alter_user_first_name_max_length'),
        ('contenttypes', '0002_remove_content_type_name'),
    ]
    operations = [migrations.RunPython(anlegen, entfernen)]
