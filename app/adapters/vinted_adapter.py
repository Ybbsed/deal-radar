from __future__ import annotations

import logging
from typing import TYPE_CHECKING

from app.adapters.base import BasePlatformAdapter, ScanResult

if TYPE_CHECKING:
    from app.models import SearchProfile

logger = logging.getLogger(__name__)


class VintedAdapter(BasePlatformAdapter):
    """
    Vorbereitetes Adapter-Grundgeruest fuer Vinted.at.

    Hinweis zur spaeteren Aktivierung:
    Vinted schuetzt /api/v2/catalog/items ueber Cloudflare, TLS-Fingerprinting und
    kurzlebige Session-Cookies. Fuer den produktiven Betrieb spaeter entweder:
      1) Playwright (Headless-Browser holt Cookies) + curl_cffi fuer API-Abrufe, oder
      2) einen externen Scraper-Proxy (z. B. Apify Actor) einbinden.
    """

    platform_name = "vinted"

    def fetch_listings(
        self,
        profile: "SearchProfile",
        *,
        is_baseline: bool = False,
        scan_tick: int = 0,
    ) -> ScanResult:
        logger.info(
            "VintedAdapter ist noch im Stub-Modus (Profil #%s '%s'). "
            "Bitte spaeter Playwright/Scraper-API anbinden.",
            profile.id,
            profile.name,
        )
        return ScanResult(
            listings=[],
            is_complete=False,
            status="ok",
            error_message="VintedAdapter Stub aktiv (noch nicht konfiguriert).",
        )
