from __future__ import annotations

import json
import logging
import re
from typing import Any, TYPE_CHECKING
from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse

import httpx
from bs4 import BeautifulSoup

from app.adapters.base import BasePlatformAdapter, RawListing, ScanResult

if TYPE_CHECKING:
    from app.models import SearchProfile

logger = logging.getLogger(__name__)

WILLHABEN_BASE = "https://www.willhaben.at"
WILLHABEN_SEARCH_BASE = "https://www.willhaben.at/iad/kaufen-und-verkaufen/marktplatz"

DEFAULT_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/128.0.0.0 Safari/537.36"
    ),
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "de-AT,de;q=0.9,en;q=0.8",
}


class WillhabenAdapter(BasePlatformAdapter):
    """
    Liest Willhaben-Suchergebnisse aus der eingebetteten __NEXT_DATA__ JSON-Struktur.
    - Stufe 1 (Liste): Baseline holt bis zu max_baseline_pages, Delta-Scan nur 1-2 Seiten.
    - Stufe 2 (Detail): Optionaler Abruf der Detailseite fuer Beschreibung/Zustand.
    """

    platform_name = "willhaben"

    def __init__(self, timeout_sec: float = 15.0, max_baseline_pages: int = 5, delta_pages: int = 2):
        self.timeout_sec = timeout_sec
        self.max_baseline_pages = max_baseline_pages
        self.delta_pages = delta_pages

    def _build_page_url(self, profile: "SearchProfile", page: int) -> str:
        if profile.query_url:
            parsed = urlparse(profile.query_url)
            params = dict(parse_qsl(parsed.query, keep_blank_values=True))
            params["page"] = str(page)
            # Standardmaessig nach neuesten Inseraten sortieren (sort=1), falls nicht gesetzt
            params.setdefault("sort", "1")
            return urlunparse(parsed._replace(query=urlencode(params)))

        params = {"keyword": profile.keywords or "", "sort": "1", "page": str(page), "rows": "30"}
        if profile.min_price is not None:
            params["PRICE_FROM"] = str(int(profile.min_price))
        if profile.max_price is not None:
            params["PRICE_TO"] = str(int(profile.max_price))
        return f"{WILLHABEN_SEARCH_BASE}?{urlencode(params)}"

    def fetch_listings(
        self,
        profile: "SearchProfile",
        *,
        is_baseline: bool = False,
        scan_tick: int = 0,
    ) -> ScanResult:
        max_pages = self.max_baseline_pages if is_baseline else self.delta_pages
        collected: list[RawListing] = []
        seen_ids: set[str] = set()

        try:
            with httpx.Client(headers=DEFAULT_HEADERS, timeout=self.timeout_sec, follow_redirects=True) as client:
                for page in range(1, max_pages + 1):
                    url = self._build_page_url(profile, page)
                    resp = client.get(url)

                    if resp.status_code in (403, 429):
                        return ScanResult(
                            listings=collected,
                            is_complete=False,
                            status="blocked",
                            error_message=f"HTTP {resp.status_code} auf Seite {page}",
                        )
                    resp.raise_for_status()

                    page_items = self._parse_next_data(resp.text)
                    if not page_items:
                        break

                    new_on_page = 0
                    for item in page_items:
                        if item.external_id not in seen_ids:
                            seen_ids.add(item.external_id)
                            collected.append(item)
                            new_on_page += 1

                    # Keine neuen Treffer mehr -> Ende der Pagination erreicht
                    if new_on_page == 0:
                        break

            # Bei Delta-Scans ist die Ergebnisliste ggf. nicht vollstaendig ueber alle Seiten
            # -> nur bei Baseline oder kleiner Ergebnismenge komplett werten.
            is_complete = is_baseline or len(collected) < (max_pages * 25)
            return ScanResult(listings=collected, is_complete=is_complete, status="ok")

        except httpx.HTTPError as exc:
            logger.warning("Willhaben HTTP-Fehler fuer Profil %s: %s", profile.id, exc)
            return ScanResult(
                listings=[],
                is_complete=False,
                status="error",
                error_message=str(exc),
            )
        except Exception as exc:
            logger.exception("Unerwarteter Willhaben-Parser-Fehler fuer Profil %s", profile.id)
            return ScanResult(
                listings=[],
                is_complete=False,
                status="error",
                error_message=str(exc),
            )

    def fetch_detail(self, listing: RawListing) -> RawListing:
        """Stufe 2: Laedt bei Bedarf Kurzbeschreibung aus der Detailseite nach."""
        if listing.description_short and len(listing.description_short) > 40:
            return listing
        try:
            with httpx.Client(headers=DEFAULT_HEADERS, timeout=self.timeout_sec, follow_redirects=True) as client:
                resp = client.get(listing.url)
                if resp.status_code != 200:
                    return listing
                soup = BeautifulSoup(resp.text, "html.parser")
                meta_desc = soup.find("meta", attrs={"name": "description"})
                if meta_desc and meta_desc.get("content"):
                    listing.description_short = str(meta_desc["content"]).strip()[:1000]
        except Exception as exc:
            logger.debug("Detail-Fetch uebersprungen fuer %s: %s", listing.external_id, exc)
        return listing

    def _parse_next_data(self, html: str) -> list[RawListing]:
        soup = BeautifulSoup(html, "html.parser")
        script = soup.find("script", id="__NEXT_DATA__")
        if not script or not script.string:
            return []

        try:
            data = json.loads(script.string)
        except json.JSONDecodeError:
            return []

        summaries = self._find_advert_summaries(data)
        listings: list[RawListing] = []
        for ad in summaries:
            parsed = self._convert_advert(ad)
            if parsed is not None:
                listings.append(parsed)
        return listings

    def _find_advert_summaries(self, node: Any) -> list[dict[str, Any]]:
        if isinstance(node, dict):
            if "advertSummary" in node and isinstance(node["advertSummary"], list):
                return node["advertSummary"]
            for value in node.values():
                found = self._find_advert_summaries(value)
                if found:
                    return found
        elif isinstance(node, list):
            for item in node:
                found = self._find_advert_summaries(item)
                if found:
                    return found
        return []

    def _convert_advert(self, ad: dict[str, Any]) -> RawListing | None:
        ext_id = str(ad.get("id") or "").strip()
        if not ext_id:
            return None

        attrs: dict[str, str] = {}
        attr_list = (ad.get("attributes") or {}).get("attribute") or []
        for entry in attr_list:
            name = entry.get("name")
            vals = entry.get("values") or []
            if name and vals:
                attrs[str(name)] = str(vals[0])

        title = (ad.get("description") or attrs.get("HEADING") or "").strip()
        if not title:
            return None

        price_raw = attrs.get("PRICE/AMOUNT") or attrs.get("PRICE") or ""
        price = self._parse_price(price_raw)
        if price is None:
            return None

        seo_url = attrs.get("SEO_URL") or ""
        if seo_url.startswith("http"):
            url = seo_url
        elif seo_url:
            url = f"{WILLHABEN_BASE}/iad/{seo_url.lstrip('/')}"
        else:
            url = f"{WILLHABEN_BASE}/iad/object?adId={ext_id}"

        postcode = attrs.get("POSTCODE", "").strip()
        location_name = attrs.get("LOCATION", "").strip()
        location = f"{postcode} {location_name}".strip() or None

        image_url = None
        img_list = (ad.get("advertImageList") or {}).get("advertImage") or []
        if img_list and isinstance(img_list[0], dict):
            image_url = img_list[0].get("mainImageUrl") or img_list[0].get("thumbnailImageUrl")

        body = (attrs.get("BODY_DYN") or "").strip()[:1000] or None
        condition = attrs.get("CONDITION") or attrs.get("STATE") or None
        paylivery = str(attrs.get("PAYLIVERY", "")).lower() in ("true", "1", "yes")

        return RawListing(
            platform="willhaben",
            external_id=ext_id,
            title=title[:300],
            price=price,
            currency="EUR",
            description_short=body,
            location=location,
            condition=condition,
            shipping_available=paylivery,
            url=url,
            image_url=image_url,
        )

    @staticmethod
    def _parse_price(raw: str) -> float | None:
        if not raw:
            return None
        cleaned = re.sub(r"[^\d,\.]", "", raw)
        if not cleaned:
            return None
        # Deutsches Format "1.250,50" -> "1250.50"
        if "," in cleaned and "." in cleaned:
            cleaned = cleaned.replace(".", "").replace(",", ".")
        elif "," in cleaned:
            cleaned = cleaned.replace(",", ".")
        try:
            return round(float(cleaned), 2)
        except ValueError:
            return None
