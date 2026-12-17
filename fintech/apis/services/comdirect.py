import re
import logging

import requests
from bs4 import BeautifulSoup
from django.http import Http404

from .request_lib import StockRequest, KeyNotFoundWarning, KeyNotFoundError, _DEFAULT_HEADERS
from ...models import Asset
from ...models_helper.currency_class import CurrencyClass

logger = logging.getLogger(__name__)

WKN_PATTERN = r"WKN:\s*(?P<WKN>[A-Z0-9]{6}),\s*"
NOT_FOUND_TEXT = "Die gewünschte Seite wurde nicht gefunden"
ERROR_CLASS = "error-page--headline headline headline--h1"

# Deutsche Börsenplätze in Reihenfolge der Präferenz. Für Werte, deren
# Comdirect-Standardseite eine ausländische Börse in Fremdwährung zeigt
# (US-Aktien: Nasdaq/NYSE, Kurs steht bis 15:30 still), wird der Kurs von hier
# geholt — gettex ist der Handelsplatz von Scalable (07:30–23:00, EUR).
GERMAN_VENUES = ("gettex", "Tradegate", "LS Exchange", "Frankfurt")
VENUE_PATTERN = r"Börse:\s*(?P<Boerse>[^,]+),"


class ComdirectRequest(StockRequest):

    def isin2wkn(self, isin: str) -> str:
        logger.info(f"Request isin2wkn {isin} from Comdirect")
        soup = self.fetch_soup(isin)
        self._check_soup_ok(soup)
        return self._extract_wkn(soup, isin)

    def isin2price(self, isin: str) -> tuple[str, str]:
        logger.info(f"Request isin2price {isin} from Comdirect")
        soup = self.fetch_soup(isin)
        self._check_soup_ok(soup)
        return self._extract_price(soup, isin)

    def isin2price_venue(self, isin: str) -> tuple[str, str, str, bool]:
        """Wie isin2price, zusätzlich (Börse, german_fallback).

        Zeigt die Standardseite keinen EUR-Kurs (US-Aktien: Nasdaq/NYSE in USD),
        wird der Kurs eines deutschen Börsenplatzes (GERMAN_VENUES) nachgeladen.
        german_fallback=True heißt: Kurs kommt von diesem Nachladen."""
        logger.info(f"Request isin2price {isin} from Comdirect")
        soup = self.fetch_soup(isin)
        self._check_soup_ok(soup)
        price, currency = self._extract_price(soup, isin)
        if currency == "EUR":
            return price, currency, self._extract_venue(soup), False
        german = self._german_venue_price(soup, isin)
        if german:
            return (*german, True)
        return price, currency, self._extract_venue(soup), False

    def _extract_venue(self, soup) -> str:
        meta_tag = soup.find("meta", {"itemprop": "description"})
        match = re.search(VENUE_PATTERN, meta_tag.get("content", "")) if meta_tag else None
        return match.group("Boerse").strip() if match else ""

    def _german_venue_price(self, soup, isin: str):
        """(Kurs, 'EUR', Börse) vom ersten verfügbaren deutschen Börsenplatz, sonst None."""
        options = {
            o.get_text(strip=True): o.get("value")
            for sel in soup.find_all("select", {"name": "ID_NOTATION"})
            for o in sel.find_all("option") if o.get("value")
        }
        base = self.base_url.replace("{isin}", isin)
        for venue in GERMAN_VENUES:
            notation = options.get(venue)
            if not notation:
                continue
            try:
                resp = requests.get(f"{base}?ID_NOTATION={notation}", timeout=10, headers=_DEFAULT_HEADERS)
                resp.raise_for_status()
                venue_soup = BeautifulSoup(resp.content, "html.parser")
                price, currency = self._extract_price(venue_soup, isin)
            except Exception as exc:
                logger.warning(f"Comdirect {venue} für {isin} fehlgeschlagen: {exc}")
                continue
            if currency == "EUR":
                logger.info(f"Comdirect [{isin}]: {venue}-Kurs {price} EUR statt Heimatbörse")
                return price, currency, venue
        logger.warning(f"Comdirect [{isin}]: kein deutscher Börsenplatz mit EUR-Kurs gefunden")
        return None

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------

    def _check_soup_ok(self, soup) -> None:
        """Raise Http404 or KeyNotFoundError when the page is not usable."""
        if soup.find(lambda tag: tag.name is not None and NOT_FOUND_TEXT in tag.text):
            raise Http404(f"Comdirect returned 'page not found' page.")
        if self.not_found_in_soup(soup, tag="h1", pattern=ERROR_CLASS):
            raise KeyNotFoundError("Unknown Soup Format on Comdirect")

    def _extract_wkn(self, soup, isin: str) -> str:
        match = re.search(WKN_PATTERN, str(soup))
        if match:
            wkn = match.group("WKN")
            logger.info(f"WKN found on Comdirect: {wkn}")
            return wkn
        raise KeyNotFoundWarning(f"WKN not found on Comdirect for {isin}")

    def _extract_price(self, soup, isin: str) -> tuple[str, str]:
        currency_pattern = CurrencyClass.get_currency_pattern()
        price_pattern = (
            # Tausenderpunkte erlaubt (z.B. "1.734,50 EUR", "3.456,00 JPY") — string2dec entfernt sie
            r"Kurs:\s*(?P<Kurs>\d{1,3}(?:\.\d{3})+,\d{1,4}|\d{1,5},\d{1,4})\s*"
            rf"(?P<Waehrung>{currency_pattern}),?"
        )

        meta_tag = soup.find("meta", {"itemprop": "description"})
        if not meta_tag:
            raise KeyNotFoundWarning(f"No meta description tag found for {isin}")

        content = meta_tag.get("content", "")
        logger.info(f"Comdirect meta content [{isin}]: {content}")

        # Alle Treffer sammeln — Comdirect listet manchmal mehrere Börsen
        # (z.B. erst USD/NYSE, dann EUR/Frankfurt). EUR wird bevorzugt.
        all_matches = list(re.finditer(price_pattern, content))
        if not all_matches:
            raise KeyNotFoundWarning(f"Price not found in Comdirect meta for {isin}: '{content}'")

        if len(all_matches) > 1:
            logger.warning(
                f"Comdirect lieferte {len(all_matches)} Kurs-Treffer für {isin}: "
                + ", ".join(f"{m.group('Kurs')} {m.group('Waehrung')}" for m in all_matches)
            )

        # EUR-Treffer bevorzugen; sonst ersten Treffer nehmen
        eur_matches = [m for m in all_matches if m.group("Waehrung") == "EUR"]
        match = eur_matches[0] if eur_matches else all_matches[0]

        price    = match.group("Kurs")
        currency = match.group("Waehrung")

        if currency != "EUR":
            logger.warning(
                f"Comdirect liefert keinen EUR-Kurs für {isin} — "
                f"nehme {price} {currency} (wird zu EUR konvertiert)"
            )

        logger.info(f"Price found [{isin}]: {price} {currency}")
        return price, currency
