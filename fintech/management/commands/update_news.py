"""
Django Management Command: update_news

Holt aktuelle News (Yahoo Finance + Google News RSS) für alle Aktien mit
Look-Through-Gesamtwert über --min-value (Basis: dieselbe Berechnung wie
/fintech/overall-stocks/, siehe services.get_news_target_rows). Neue Artikel
werden in NewsArticle gespeichert (dedupliziert über den Link).

Bewusst als periodischer Cron-Lauf gedacht, nicht als Live-Abruf beim
Seitenaufruf von /fintech/news-feed/ — sonst würde jeder Page-Load Dutzende
externe Requests an Yahoo/Google auslösen.

Aufruf:
python manage.py update_news
python manage.py update_news --min-value 5000
python manage.py update_news --dry-run
python manage.py update_news --percent 10   # Round Robin: 10 % der Aktien, ältester Versuch zuerst

--percent auch über POST /fintech/trigger/api/update_news/?percent=10 (fintech/triggers.py); Reihenfolge
und Zeitbudget über tasks/rotation.py (Schlüssel row_key der Look-Through-Zeile).
"""

import logging
from decimal import Decimal, InvalidOperation

from django.core.management.base import BaseCommand, CommandError

from fintech.models import Asset, NewsArticle
from tasks.rotation import DEFAULT_TIME_BUDGET, Budget, check_percent, mark, pick
from tasks.runner import TrackedCommandMixin
from fintech.services import get_news_target_rows
from fintech.apis.services.yahoo_finance import YahooFinanceRequest
from fintech.apis.services.google_news import GoogleNewsRequest

logger = logging.getLogger(__name__)

DEFAULT_MIN_VALUE = Decimal("3000")
NEWS_PER_COMPANY_PER_PROVIDER = 5
ROTATION_JOB = "update_news"  # Schlüssel für tasks.RoundRobinMark (--percent)


class Command(TrackedCommandMixin, BaseCommand):
    help = "Holt News (Yahoo Finance + Google News) für Aktien mit Look-Through-Wert über einer Schwelle."
    task_command = "update_news"

    def add_arguments(self, parser):
        parser.add_argument(
            "--min-value", type=str, default=str(DEFAULT_MIN_VALUE),
            help="Nur Aktien mit Look-Through-Gesamtwert über diesem EUR-Betrag (Default: 3000).",
        )
        parser.add_argument("--dry-run", action="store_true", help="Nichts speichern, nur anzeigen.")
        parser.add_argument(
            "--percent", type=float,
            help="Round Robin: nur diesen Anteil (in %%) der Aktien, ältester Versuch zuerst.",
        )
        parser.add_argument(
            "--time-budget", type=float, default=None,
            help=f"Nur mit --percent: Zeitbudget in Sekunden (Default {DEFAULT_TIME_BUDGET}).",
        )

    def handle(self, *args, **options):
        try:
            min_value = Decimal(options["min_value"])
        except InvalidOperation:
            raise CommandError(f"--min-value '{options['min_value']}' ist keine gültige Zahl.")
        dry_run = options["dry_run"]
        percent = options.get("percent")
        check_percent(percent)
        time_budget = options.get("time_budget")
        if percent is not None and time_budget is None:
            time_budget = DEFAULT_TIME_BUDGET
        budget = Budget(time_budget if percent is not None else None)
        # Ergebnis für Aufrufer, die das Command-Objekt selbst ausführen (fintech/triggers.py)
        self.results = {"selected": 0, "updated": [], "failed": [], "deferred": []}

        rows = get_news_target_rows(min_value)
        self.stdout.write(f"{len(rows)} Aktie(n) über {min_value} € Look-Through-Wert.")
        if percent is not None:
            rows = pick(ROTATION_JOB, rows, percent, key=self._row_key)
            self.stdout.write(f"Round Robin {percent:g} %: {len(rows)} Aktie(n) in diesem Lauf.")
        self.results["selected"] = len(rows)
        if not rows:
            return

        yahoo = YahooFinanceRequest()
        google = GoogleNewsRequest()

        created = 0
        skipped_duplicate = 0
        errors = 0

        for row in rows:
            name = row["name"]
            isin = row["isin"]
            if budget.exhausted:
                self.results["deferred"].append({"isin": isin, "name": name})
                continue
            if percent is not None and not dry_run:
                mark(ROTATION_JOB, self._row_key(row))
            errors_before, created_before = errors, created
            # compute_stock_lookthrough_rows() liefert nur die ISIN, nicht das
            # Asset-Objekt (row_key kann bei manuell erfassten Fonds-Positionen
            # ohne Match auch ein synthetischer Key statt einer ISIN sein).
            asset = Asset.objects.filter(isin=isin).first() if isin else None

            if isin:
                try:
                    items = yahoo.isin2news(isin, count=NEWS_PER_COMPANY_PER_PROVIDER)
                    for item in items:
                        result = self._save(item, asset, name, NewsArticle.Provider.YAHOO, dry_run)
                        created += result == "created"
                        skipped_duplicate += result == "duplicate"
                except Exception as exc:
                    errors += 1
                    logger.warning(f"Yahoo News fehlgeschlagen für {isin} ({name}): {exc}")

            try:
                items = google.search_news(f"{name} Aktie", count=NEWS_PER_COMPANY_PER_PROVIDER)
                for item in items:
                    result = self._save(item, asset, name, NewsArticle.Provider.GOOGLE, dry_run)
                    created += result == "created"
                    skipped_duplicate += result == "duplicate"
            except Exception as exc:
                errors += 1
                logger.warning(f"Google News fehlgeschlagen für {name}: {exc}")

            result_row = {"isin": isin, "name": name, "new_articles": created - created_before}
            if errors > errors_before:
                self.results["failed"].append({**result_row, "error": f"{errors - errors_before} Quelle(n) fehlgeschlagen"})
            else:
                self.results["updated"].append(result_row)

        deferred = len(self.results["deferred"])
        self.stdout.write(self.style.SUCCESS(
            f"Fertig: {created} neue Artikel, {skipped_duplicate} bereits bekannt, {errors} Fehler."
            + (f" {deferred} Aktie(n) wegen Zeitbudget auf den nächsten Lauf verschoben." if deferred else "")
        ))

    @staticmethod
    def _row_key(row) -> str:
        return row.get("isin") or row.get("row_key") or row["name"]

    def _save(self, item: dict, asset, company_name: str, provider: str, dry_run: bool) -> str:
        if dry_run:
            self.stdout.write(f"DRY [{provider}] {item['title']} — {item['link'][:70]}")
            return "dry"

        _, was_created = NewsArticle.objects.get_or_create(
            link=item["link"],
            defaults={
                "asset": asset,
                "company_name": company_name,
                "title": item["title"][:500],
                "source": item["source"][:100],
                "provider": provider,
                "thumbnail_url": item.get("thumbnail_url"),
                "published_at": item.get("published_at"),
            },
        )
        return "created" if was_created else "duplicate"
