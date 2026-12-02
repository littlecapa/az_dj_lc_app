"""Admin der Turnieranmeldung: der Admin darf alles; jede Änderung landet im Protokoll."""
from django import forms
from django.contrib import admin
from django.urls import reverse
from django.utils.html import format_html

from .models import (AKTION_ANGEMELDET, AKTION_GEAENDERT, AKTION_GEBURTSDATUM, AKTION_GELOESCHT, STATUS_ANGEMELDET,
                     Anmeldung, Protokoll, Turnier, geburtsdatum_normalisieren)


class AnmeldungForm(forms.ModelForm):
    geburtsdatum_neu = forms.CharField(
        label='Geburtsdatum (neu setzen)', required=False, max_length=10,
        help_text='TT.MM.JJJJ. Leer lassen = unverändert. Bei neuen Anmeldungen Pflicht.')

    class Meta:
        model = Anmeldung
        fields = ('turnier', 'vorname', 'name', 'verein', 'wertungszahl', 'status')

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for f in ('verein', 'wertungszahl'):  # Pflicht wie im Widget; im Modell optional wegen Altdaten
            self.fields[f].required = True
        if not self.instance.pk:
            self.fields['verein'].initial = 'SC Bonn Beuel'
            self.fields['wertungszahl'].initial = 1000

    def clean_geburtsdatum_neu(self):
        wert = self.cleaned_data.get('geburtsdatum_neu', '').strip()
        if not wert:
            if not self.instance.pk:
                raise forms.ValidationError('Für eine neue Anmeldung bitte das Geburtsdatum angeben.')
            return ''
        normalisiert = geburtsdatum_normalisieren(wert)
        if not normalisiert:
            raise forms.ValidationError('Bitte als TT.MM.JJJJ angeben, z. B. 01.02.2010.')
        return normalisiert


class AnmeldungInline(admin.TabularInline):
    model = Anmeldung
    extra = 0
    fields = ('name', 'vorname', 'verein', 'wertungszahl', 'status', 'bearbeiten')
    readonly_fields = fields
    can_delete = False
    show_change_link = False

    def has_add_permission(self, request, obj=None):
        return False

    @admin.display(description='')
    def bearbeiten(self, obj):
        return format_html('<a href="{}">bearbeiten</a>',
                           reverse('admin:turnieranmeldung_anmeldung_change', args=[obj.pk]))


@admin.register(Turnier)
class TurnierAdmin(admin.ModelAdmin):
    list_display = ('datum', 'art', 'aktiv', 'teilnehmerzahl', 'anmeldeschluss', 'bemerkung', 'export_link')
    list_filter = ('art', 'aktiv')
    date_hierarchy = 'datum'
    inlines = [AnmeldungInline]

    def delete_model(self, request, obj):
        for a in obj.anmeldungen.all():
            Protokoll.schreiben(a, AKTION_GELOESCHT, vorher=a.daten(), user=request.user)
        super().delete_model(request, obj)

    def delete_queryset(self, request, queryset):
        for obj in queryset:
            self.delete_model(request, obj)

    @admin.display(description='Angemeldet')
    def teilnehmerzahl(self, obj):
        return obj.anmeldungen.filter(status=STATUS_ANGEMELDET).count()

    @admin.display(description='Swiss-Chess')
    def export_link(self, obj):
        return format_html('<a href="{}">Export</a>', reverse('turnieranmeldung:export', args=[obj.pk]))


@admin.register(Anmeldung)
class AnmeldungAdmin(admin.ModelAdmin):
    form = AnmeldungForm
    list_display = ('name', 'vorname', 'verein', 'wertungszahl', 'turnier', 'status', 'angelegt_am', 'gesperrt_bis')
    list_filter = ('status', 'turnier__art', 'turnier')
    search_fields = ('name', 'vorname', 'verein')
    readonly_fields = ('angelegt_am', 'geaendert_am', 'fehlversuche', 'gesperrt_bis')
    actions = ['sperre_aufheben']

    def save_model(self, request, obj, form, change):
        vorher = Anmeldung.objects.get(pk=obj.pk).daten() if change else {}
        neues_datum = form.cleaned_data.get('geburtsdatum_neu')
        if neues_datum:
            obj.geburtsdatum_setzen(neues_datum)
            obj.fehlversuche, obj.gesperrt_bis = 0, None
        super().save_model(request, obj, form, change)
        if not change:
            Protokoll.schreiben(obj, AKTION_ANGEMELDET, nachher=obj.daten(), user=request.user)
            return
        if obj.daten() != vorher:
            Protokoll.schreiben(obj, AKTION_GEAENDERT, vorher=vorher, nachher=obj.daten(), user=request.user)
        if neues_datum:
            Protokoll.schreiben(obj, AKTION_GEBURTSDATUM, user=request.user)

    def delete_model(self, request, obj):
        Protokoll.schreiben(obj, AKTION_GELOESCHT, vorher=obj.daten(), user=request.user)
        super().delete_model(request, obj)

    def delete_queryset(self, request, queryset):
        for obj in queryset:
            self.delete_model(request, obj)

    @admin.action(description='Sperre nach falschen Geburtsdaten aufheben')
    def sperre_aufheben(self, request, queryset):
        queryset.update(fehlversuche=0, gesperrt_bis=None)


@admin.register(Protokoll)
class ProtokollAdmin(admin.ModelAdmin):
    list_display = ('zeit', 'spieler', 'turnier', 'aktion', 'durch', 'vorher', 'nachher')
    list_filter = ('aktion', 'turnier')
    search_fields = ('spieler', 'durch')

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False
