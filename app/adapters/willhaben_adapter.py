from __future__ import annotations

import json
import logging
import random
import re
import time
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

AUSTRIAN_STATES = {
    "wien",
    "niederösterreich",
    "oberösterreich",
    "steiermark",
    "tirol",
    "salzburg",
    "kärnten",
    "vorarlberg",
    "burgenland",
}


class WillhabenAdapter(BasePlatformAdapter):
    """
    Liest Willhaben-Suchergebnisse aus der eingebetteten __NEXT_DATA__ JSON-Struktur.
    - Unterstuetzt jetzt auch die KOMBINATION aus Willhaben-Kategorie-URL (`query_url`)
      und kommagetrennten `keywords`:
      Ist `query_url` gesetzt (z. B. Willhaben-Kategorie "Games & Konsolen" inkl. Privat-Filter),
      bleiben Pfad & Kategorie-Parameter erhalten und jedes Keyword wird gezielt in genau dieser
      Kategorie abgefragt.
    """

    platform_name = "willhaben"

    def __init__(
        self,
        timeout_sec: float = 15.0,
        max_baseline_pages: int = 4,
        delta_pages: int = 2,
        rows_per_page: int = 30,
        request_delay_range: tuple[float, float] = (0.30, 0.65),
    ):
        self.timeout_sec = timeout_sec
        self.max_baseline_pages = max_baseline_pages
        self.delta_pages = delta_pages
        self.rows_per_page = rows_per_page
        self.request_delay_range = request_delay_range

    @staticmethod
    def split_keywords(raw_keywords: str | None) -> list[str]:
        if not raw_keywords:
            return []
        parts = [kw.strip() for kw in raw_keywords.split(",") if kw.strip()]
        unique: list[str] = []
        seen: set[str] = set()
        for kw in parts:
            low = kw.lower()
            if low not in seen:
                seen.add(low)
                unique.append(kw)
        return unique

    def _build_page_url(self, profile: "SearchProfile", page: int, keyword: str | None = None) -> str:
        if profile.query_url and profile.query_url.strip():
            parsed = urlparse(profile.query_url.strip())
            # Bestehende Query-Parameter (z. B. Kategorie-/Privat-Filter aus Willhaben) behalten,
            # aber Mehrfachparameter (wie attribute_tree_level_0) korrekt als Liste erhalten!
            raw_pairs = parse_qsl(parsed.query, keep_blank_values=True)
            override_keys = {"page", "sort", "rows"}
            if keyword is not None:
                override_keys.add("keyword")

            existing_keys = {k for k, _ in raw_pairs}
            if profile.min_price is not None and "PRICE_FROM" not in existing_keys:
                override_keys.add("PRICE_FROM")
            if profile.max_price is not None and "PRICE_TO" not in existing_keys:
                override_keys.add("PRICE_TO")

            filtered_pairs = [(k, v) for k, v in raw_pairs if k not in override_keys]
            if keyword is not None:
                filtered_pairs.append(("keyword", keyword))
            filtered_pairs.append(("sort", "1"))
            filtered_pairs.append(("page", str(page)))
            filtered_pairs.append(("rows", str(self.rows_per_page)))
            if profile.min_price is not None and "PRICE_FROM" not in existing_keys:
                filtered_pairs.append(("PRICE_FROM", str(int(profile.min_price))))
            if profile.max_price is not None and "PRICE_TO" not in existing_keys:
                filtered_pairs.append(("PRICE_TO", str(int(profile.max_price))))

            return urlunparse(parsed._replace(query=urlencode(filtered_pairs)))

        params: dict[str, str] = {
            "keyword": keyword if keyword is not None else (profile.keywords or ""),
            "sort": "1",
            "page": str(page),
            "rows": str(self.rows_per_page),
        }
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
        kw_list = self.split_keywords(profile.keywords)
        # Wenn keywords vorhanden sind, immer einzeln iterieren (auch innerhalb von query_url!).
        # Wenn keine keywords da sind, direkt die query_url (oder leere Suche) paginieren.
        keywords: list[str | None] = kw_list if kw_list else [None]
        is_multi_kw = len(keywords) > 1

        if is_multi_kw:
            max_pages = 2 if is_baseline else 1
        else:
            max_pages = self.max_baseline_pages if is_baseline else self.delta_pages

        collected: list[RawListing] = []
        seen_ids: set[str] = set()
        all_queries_exhausted = True
        request_count = 0

        try:
            with httpx.Client(headers=DEFAULT_HEADERS, timeout=self.timeout_sec, follow_redirects=True) as client:
                for kw in keywords:
                    kw_exhausted = False
                    for page in range(1, max_pages + 1):
                        if request_count > 0:
                            time.sleep(random.uniform(*self.request_delay_range))

                        url = self._build_page_url(profile, page, keyword=kw)
                        resp = client.get(url)
                        request_count += 1

                        if resp.status_code in (403, 429):
                            return ScanResult(
                                listings=collected,
                                is_complete=False,
                                status="blocked",
                                error_message=f"HTTP {resp.status_code} bei Keyword={kw!r} Seite {page}",
                            )
                        resp.raise_for_status()

                        page_items = self._parse_next_data(resp.text)
                        if not page_items:
                            kw_exhausted = True
                            break

                        new_on_page = 0
                        for item in page_items:
                            if item.external_id not in seen_ids:
                                seen_ids.add(item.external_id)
                                collected.append(item)
                                new_on_page += 1

                        if len(page_items) < (self.rows_per_page - 2) or new_on_page == 0:
                            kw_exhausted = True
                            break

                    if not kw_exhausted:
                        all_queries_exhausted = False

            is_complete = is_baseline or all_queries_exhausted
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

        raw_condition = (
            attrs.get("CONDITION")
            or attrs.get("PRODUCT_CONDITION")
            or attrs.get("ITEM_CONDITION")
            or None
        )
        if raw_condition and raw_condition.strip().lower() in AUSTRIAN_STATES:
            raw_condition = None

        paylivery = str(attrs.get("PAYLIVERY", "")).lower() in ("true", "1", "yes")

        return RawListing(
            platform="willhaben",
            external_id=ext_id,
            title=title[:300],
            price=price,
            currency="EUR",
            description_short=body,
            location=location,
            condition=raw_condition,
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
        if "," in cleaned and "." in cleaned:
            cleaned = cleaned.replace(".", "").replace(",", ".")
        elif "," in cleaned:
            cleaned = cleaned.replace(",", ".")
        try:
            return round(float(cleaned), 2)
        except ValueError:
            return None
