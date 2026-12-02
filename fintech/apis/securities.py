"""
GET /fintech/securities/{isin}/price?type=Stock|ETF|Certificate

Returns:
    200  {"isin": "...", "price_eur": "12.34", "type": "Stock"}
    400  {"error": "...", "detail": "..."}
    404  {"error": "Not Found", "detail": "Price could not be retrieved for ISIN ..."}
    500  {"error": "Internal Server Error", "detail": "..."}

Authentication: X-Api-Key header (FINTECH_API_KEY) oder Admin-Login (is_superuser).
"""

import logging
import re
from decimal import Decimal
from typing import Optional
from ..models_helper.asset_class import AssetClass
from ..models import Asset

from django.conf import settings
from django.http import JsonResponse
from django.views import View

from .services.provider_manager import ProviderManager

logger = logging.getLogger(__name__)

ISIN_RE = re.compile(r"^[A-Z]{2}[A-Z0-9]{10}$")
SUPPORTED_TYPES = list(AssetClass.values)

# One shared instance per process — holds the in-memory SoupCache
_provider_manager = ProviderManager()


def _is_authorized(request) -> bool:
    api_key = getattr(settings, "FINTECH_API_KEY", None)
    if api_key and request.headers.get("X-Api-Key", "") == api_key:
        return True
    return request.user.is_active and request.user.is_superuser


class SecurityPriceView(View):
    """Return the current EUR price for a given ISIN."""

    http_method_names = ["get"]

    def get(self, request, isin: str):
        if not _is_authorized(request):
            return JsonResponse({"error": "Unauthorized"}, status=401)
        isin = isin.upper().strip()

        # --- validate ISIN ---
        if not ISIN_RE.match(isin):
            return JsonResponse(
                {"error": "Bad Request", "detail": f"'{isin}' is not a valid ISIN."},
                status=400,
            )

        # --- validate type ---
        security_type = request.GET.get("type", "Stock")
        if security_type not in SUPPORTED_TYPES:
            return JsonResponse(
                {
                    "error": "Bad Request",
                    "detail": f"Query param 'type' must be one of {sorted(SUPPORTED_TYPES)}.",
                },
                status=400,
            )

        # --- fetch price ---
        yahoo_symbol = Asset.objects.filter(isin=isin).values_list("yahoo_symbol", flat=True).first()
        try:
            price: Optional[Decimal] = _provider_manager.isin2price(isin, security_type, yahoo_symbol=yahoo_symbol)
        except ValueError as exc:
            return JsonResponse({"error": "Bad Request", "detail": str(exc)}, status=400)
        except Exception as exc:
            logger.exception(f"Unexpected error fetching price for {isin}")
            return JsonResponse(
                {"error": "Internal Server Error", "detail": str(exc)}, status=500
            )

        if price is None:
            return JsonResponse(
                {
                    "error": "Not Found",
                    "detail": f"Price could not be retrieved for ISIN {isin}.",
                },
                status=404,
            )

        return JsonResponse(
            {
                "isin": isin,
                "type": security_type,
                "price_eur": str(round(price, 4)),
                "currency": "EUR",
            }
        )
