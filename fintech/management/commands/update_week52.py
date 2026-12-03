"""
Django Management Command: update_week52

Holt fehlende oder abgelaufene 52-Wochen-Hochs/-Tiefs (FiftyTwoWeekRange) für alle Assets mit Bestand
(quantity > 0, wie /fintech/overall/) — Yahoo Finance, Fallback Comdirect, Werte in EUR. Bisher passierte das
nur beim Aufruf von /fintech/overall/ (views._enrich_week52); der Command erledigt es vorab im Hintergrund.

Unverändert bleiben: gesperrte Einträge (skip_yahoo) und noch gültige (FiftyTwoWeekRange.is_expired) —
insbesondere die von Price.save() laufend fortgeschriebenen Einträge mit Datum.

Aufruf:
python manage.py update_week52
python manage.py update_week52 --dry-run
python manage.py update_week52 --isin DE0007164600
python manage.py update_week52 --percent 10   # höchstens 10 % aller Assets je Lauf, ältester Versuch zuerst

--percent auch über POST /fintech/trigger/api/update_week52/?percent=10 (fintech/triggers.py). Der Anteil
bezieht sich auf alle Assets mit Bestand, ausgewählt wird aber nur unter den fälligen (fehlend/abgelaufen).
"""

import logging

from django.core.management.base import BaseCommand
from django.utils import timezone

from fintech.models import Asset, FiftyTwoWeekRange
from tasks.rotation import DEFAULT_TIME_BUDGET, Budget, check_percent, mark, pick
from tasks.runner import TrackedCommandMixin

logger = logging.getLogger(__name__)

ROTATION_JOB = "update_week52"  # Schlüssel für tasks.RoundRobinMark (--percent)


def fetch_week52_eur(isin):
    """(high_eur, low_eur, provider) über Yahoo, Fallback Comdirect. Wirft eine Exception, wenn beide scheitern."""
    from fintech.apis.services.comdirect_finance import ComdirectFinanceRequest
    from fintech.apis.services.yahoo_finance import YahooFinanceRequest
    from fintech.libs.currency_utils import to_eur

    errors = []
    for provider, request in (("yahoo", YahooFinanceRequest()), ("comdirect", ComdirectFinanceRequest())):
        try:
            data = request.isin2week52(isin)
        except Exception as exc:
            errors.append(f"{provider}: {exc}")
            continue
        currency = data.get("currency", "EUR")
        return to_eur(data["high"], currency), to_eur(data["low"], currency), provider
    raise RuntimeError("; ".join(errors))


class Command(TrackedCommandMixin, BaseCommand):
    help = "Holt fehlende oder abgelaufene 52-Wochen-Hochs/-Tiefs für alle Assets mit Bestand."
    task_command = "update_week52"
    untracked_options = ("dry_run", "isin")

    def add_arguments(self, parser):
        parser.add_argument("--dry-run", action="store_true", help="Nur anzeigen, was geholt würde.")
        parser.add_argument("--isin", type=str, help="Nur dieses Asset.")
        parser.add_argument(
            "--percent", type=float,
            help="Round Robin: höchstens diesen Anteil (in %%) aller Assets je Lauf, nur fällige.",
        )
        parser.add_argument(
            "--time-budget", type=float, default=None,
            help=f"Nur mit --percent: Zeitbudget in Sekunden (Default {DEFAULT_TIME_BUDGET}).",
        )

    def handle(self, *args, **options):
        dry_run = options["dry_run"]
        percent = options.get("percent")
        check_percent(percent)
        time_budget = options.get("time_budget")
        if percent is not None and time_budget is None:
            time_budget = DEFAULT_TIME_BUDGET
        budget = Budget(time_budget if percent is not None else None)
        # Ergebnis für Aufrufer, die das Command-Objekt selbst ausführen (fintech/triggers.py)
        self.results = {"selected": 0, "due": 0, "updated": [], "failed": [], "deferred": []}

        assets = Asset.objects.filter(holdings__quantity__gt=0).distinct().order_by("isin")
        if options.get("isin"):
            assets = assets.filter(isin=options["isin"].upper())
        assets = list(assets)
        ranges = {r.asset_id: r for r in FiftyTwoWeekRange.objects.filter(asset__in=assets)}

        due = [a for a in assets if self._is_due(ranges.get(a.pk))]
        self.results["due"] = len(due)
        if percent is not None:
            due = pick(ROTATION_JOB, due, percent, key=lambda a: a.isin, total=len(assets))
        self.results["selected"] = len(due)
        self.stdout.write(f"{len(assets)} Asset(s) mit Bestand, {self.results['due']} fällig, {len(due)} in diesem Lauf.")

        for asset in due:
            row = {"isin": asset.isin, "name": asset.name}
            if budget.exhausted:
                self.results["deferred"].append(row)
                continue
            if dry_run:
                self.stdout.write(f"DRY {asset.isin} ({asset.name}) würde geholt")
                continue
            if percent is not None:
                mark(ROTATION_JOB, asset.isin)
            try:
                high, low, provider = fetch_week52_eur(asset.isin)
                FiftyTwoWeekRange.objects.update_or_create(asset=asset, defaults={
                    "week52_high": high, "week52_high_date": None,
                    "week52_low": low, "week52_low_date": None,
                    "fetched_at": timezone.now(),
                })
            except Exception as exc:
                logger.warning(f"52W fehlgeschlagen für {asset.isin}: {exc}")
                self.stdout.write(self.style.ERROR(f"ERR {asset.isin} — {exc}"))
                self.results["failed"].append({**row, "error": str(exc)})
                continue
            self.stdout.write(self.style.SUCCESS(f"OK {asset.isin} — H={high:.4f} T={low:.4f} EUR ({provider})"))
            self.results["updated"].append({**row, "high": str(high), "low": str(low), "provider": provider})

        self.stdout.write(
            f"Fertig: {len(self.results['updated'])} aktualisiert, {len(self.results['failed'])} Fehler"
            + (f", {len(self.results['deferred'])} auf den nächsten Lauf verschoben" if self.results["deferred"] else "")
            + "."
        )

    @staticmethod
    def _is_due(rng) -> bool:
        if rng is None:
            return True
        if rng.skip_yahoo:
            return False  # Blacklist: nie neu holen
        return rng.is_expired()
