from django.apps import AppConfig


class TurnieranmeldungConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "turnieranmeldung"
    verbose_name = "Turnieranmeldung (SC Bonn Beuel)"

    def ready(self):
        # CORS nur für die Anmelde-API und nur für die Vereins-Homepage freigeben (siehe settings.SCBB_ANMELDUNG_ORIGINS).
        from corsheaders.signals import check_request_enabled

        from .cors import vereinsseite_darf

        check_request_enabled.connect(vereinsseite_darf, dispatch_uid='turnieranmeldung_cors')
