from __future__ import annotations

import logging
import random
import re
import time
from typing import Any, TYPE_CHECKING
from urllib.parse import parse_qsl, urlencode, urlparse

import httpx

from app.adapters.base import BasePlatformAdapter, RawListing, ScanResult
from app.config import get_settings
from app.filters import classify_vinted_origin, normalize_country_code

if TYPE_CHECKING:
    from app.models import SearchProfile

logger = logging.getLogger(__name__)

VINTED_WEB_BASE = "https://www.vinted.at"
VINTED_API_ENDPOINTS = (
    "https://api.vinted.at/svc-catalogue/items",
    "https://www.vinted.at/api/v2/catalog/items",
)

VINTED_API_HEADERS = {
    "Accept": "application/json, text/plain, */*",
    "Accept-Language": "de-AT,de;q=0.9,en;q=0.8",
    "Origin": VINTED_WEB_BASE,
    "Referer": f"{VINTED_WEB_BASE}/catalog",
    "Platform": "web",
    "Locale": "de-AT",
    "X-Next-App": "marketplace-web",
}

DETAIL_COUNTRY_PATTERNS = (
    re.compile(r'"country_iso_code"\s*:\s*"([A-Za-z]{2})"'),
    re.compile(r'"country_code"\s*:\s*"([A-Za-z]{2})"'),
    re.compile(r'"country_title_local"\s*:\s*"([^"]{2,40})"'),
    re.compile(r'"country_title"\s*:\s*"([^"]{2,40})"'),
)
DETAIL_CITY_RE = re.compile(r'"city"\s*:\s*"([^"]{2,40})"')
DETAIL_DESC_RE = re.compile(r'"description"\s*:\s*"([^"]{5,400})"')


def _create_vinted_session(timeout_sec: float):
    try:
        from curl_cffi import requests as cffi_requests

        return cffi_requests.Session(impersonate="chrome", timeout=timeout_sec), "curl_cffi"
    except ImportError:
        logger.warning("curl_cffi nicht installiert - nutze httpx-Fallback fuer Vinted.")
        client = httpx.Client(
            headers={
                "User-Agent": (
                    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                    "AppleWebKit/537.36 (KHTML, like Gecko) "
                    "Chrome/131.0.0.0 Safari/537.36"
                ),
                "Accept-Language": "de-AT,de;q=0.9,en;q=0.8",
            },
            timeout=timeout_sec,
            follow_redirects=True,
        )
        return client, "httpx"


class VintedAdapter(BasePlatformAdapter):
    """
    Liest oeffentliche Inserate von vinted.at ueber die Katalog-API und erkennt Herkunft/Sprache:
    - Oesterreich / DACH (je nach VINTED_ALLOWED_COUNTRIES): normaler Feed & Alerts.
    - Ausland (FR, IT, ES, NL, BE, PL, DE...): wird als `is_foreign=True` markiert und im Worker
      AUSSCHLIESSLICH dann durchgelassen, wenn Gemini es als SUPER-HOT oder Top-Empfehlung freigibt.
    """

    platform_name = "vinted"

    def __init__(
        self,
        timeout_sec: float = 15.0,
        per_page: int = 24,
        max_keywords_per_run: int = 6,
        request_delay_range: tuple[float, float] = (0.60, 1.25),
    ):
        self.timeout_sec = timeout_sec
        self.per_page = per_page
        self.max_keywords_per_run = max_keywords_per_run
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

    def _warmup_cookies(self, session: Any) -> bool:
        for path in ("/catalog", "/"):
            try:
                resp = session.get(
                    f"{VINTED_WEB_BASE}{path}",
                    headers={
                        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
                        "Accept-Language": "de-AT,de;q=0.9,en;q=0.8",
                    },
                )
                if getattr(resp, "status_code", 0) in (200, 301, 302, 304, 404):
                    return True
            except Exception as exc:
                logger.debug("Vinted Cookie-Warmup (%s) fehlgeschlagen: %s", path, exc)
        return False

    def _build_api_params(self, profile: "SearchProfile", keyword: str | None, page: int) -> dict[str, Any]:
        params: dict[str, Any] = {
            "page": page,
            "per_page": self.per_page,
            "order": "newest_first",
            "currency": "EUR",
        }
        if profile.query_url and profile.query_url.strip():
            parsed = urlparse(profile.query_url.strip())
            for k, v in parse_qsl(parsed.query, keep_blank_values=True):
                if k in ("catalog_ids[]", "catalog[]", "catalog_ids", "brand_ids[]", "status_ids[]", "search_text"):
                    params[k] = v

        if keyword:
            params["search_text"] = keyword
        if profile.min_price is not None:
            params["price_from"] = int(profile.min_price)
        if profile.max_price is not None:
            params["price_to"] = int(profile.max_price)
        return params

    def _query_catalog(self, session: Any, params: dict[str, Any]) -> tuple[int, dict[str, Any] | None, str]:
        qs = urlencode(params, doseq=True)
        last_status = 0
        last_url = ""
        for base in VINTED_API_ENDPOINTS:
            url = f"{base}?{qs}"
            last_url = url
            resp = session.get(url, headers=VINTED_API_HEADERS)
            status = int(getattr(resp, "status_code", 0))
            last_status = status

            if status == 401:
                time.sleep(0.8)
                self._warmup_cookies(session)
                resp = session.get(url, headers=VINTED_API_HEADERS)
                status = int(getattr(resp, "status_code", 0))
                last_status = status

            if status == 200:
                try:
                    return 200, resp.json(), url
                except Exception:
                    return 403, None, url
            if status == 404:
                continue
            return status, None, url
        return last_status, None, last_url

    def fetch_listings(
        self,
        profile: "SearchProfile",
        *,
        is_baseline: bool = False,
        scan_tick: int = 0,
    ) -> ScanResult:
        kw_list = self.split_keywords(profile.keywords)
        if not kw_list:
            keywords: list[str | None] = [None]
        else:
            if len(kw_list) > self.max_keywords_per_run and not is_baseline:
                offset = (scan_tick * self.max_keywords_per_run) % len(kw_list)
                rotated = kw_list[offset:] + kw_list[:offset]
                keywords = rotated[: self.max_keywords_per_run]
            else:
                keywords = kw_list[: self.max_keywords_per_run]

        allowed_countries = get_settings().vinted_allowed_countries
        collected: list[RawListing] = []
        seen_ids: set[str] = set()
        session, engine_name = _create_vinted_session(self.timeout_sec)

        try:
            self._warmup_cookies(session)

            for idx, kw in enumerate(keywords):
                if idx > 0:
                    time.sleep(random.uniform(*self.request_delay_range))

                params = self._build_api_params(profile, kw, page=1)
                status_code, payload, used_url = self._query_catalog(session, params)

                if status_code in (401, 403, 429):
                    return ScanResult(
                        listings=collected,
                        is_complete=False,
                        status="blocked",
                        error_message=f"Vinted HTTP {status_code} ({engine_name}) bei Keyword={kw!r}",
                    )
                if status_code != 200 or payload is None:
                    return ScanResult(
                        listings=collected,
                        is_complete=False,
                        status="error",
                        error_message=f"Vinted HTTP {status_code} bei {used_url}",
                    )

                items = payload.get("items") or payload.get("catalog_items") or []
                for raw_item in items:
                    parsed = self._convert_item(raw_item, allowed_countries)
                    if parsed and parsed.external_id not in seen_ids:
                        seen_ids.add(parsed.external_id)
                        collected.append(parsed)

            return ScanResult(listings=collected, is_complete=False, status="ok")

        except Exception as exc:
            logger.warning("Vinted-Fehler fuer Profil #%s (%s): %s", profile.id, engine_name, exc)
            return ScanResult(
                listings=collected,
                is_complete=False,
                status="error",
                error_message=str(exc)[:250],
            )
        finally:
            try:
                session.close()
            except Exception:
                pass

    def fetch_detail(self, listing: RawListing) -> RawListing:
        """
        Optionaler Detail-Abruf (wird nur fuer wenige neue/unklare Top-Kandidaten genutzt):
        Versucht das exakte Verkaeufer-Land (AT vs. FR/IT/DE) aus der Artikelseite auszulesen.
        """
        allowed_countries = get_settings().vinted_allowed_countries
        session, _ = _create_vinted_session(timeout_sec=10.0)
        try:
            resp = session.get(
                listing.url,
                headers={
                    "Accept": "text/html,application/xhtml+xml",
                    "Accept-Language": "de-AT,de;q=0.9,en;q=0.8",
                },
            )
            if int(getattr(resp, "status_code", 0)) != 200:
                return listing
            html = str(resp.text or "")
            if not html:
                return listing

            found_code = None
            for pat in DETAIL_COUNTRY_PATTERNS:
                m = pat.search(html)
                if m:
                    found_code = normalize_country_code(m.group(1))
                    if found_code:
                        break

            m_city = DETAIL_CITY_RE.search(html)
            city = m_city.group(1).strip() if m_city else None

            desc = listing.description_short
            m_desc = DETAIL_DESC_RE.search(html)
            if m_desc:
                raw_desc = m_desc.group(1).replace("\\n", " ").strip()
                if len(raw_desc) > len(desc or ""):
                    desc = raw_desc[:400]

            if found_code or city or desc != listing.description_short:
                loc_label, resolved_code, is_foreign, _ = classify_vinted_origin(
                    title=listing.title,
                    description_short=desc,
                    country_code=found_code or listing.country_code,
                    city=city,
                    allowed_countries=allowed_countries,
                )
                listing.location = loc_label
                listing.country_code = resolved_code
                listing.is_foreign = is_foreign
                listing.description_short = desc
            return listing
        except Exception as exc:
            logger.debug("Vinted Detail-Check uebersprungen fuer %s: %s", listing.external_id, exc)
            return listing
        finally:
            try:
                session.close()
            except Exception:
                pass

    def _convert_item(self, item: dict[str, Any], allowed_countries: tuple[str, ...]) -> RawListing | None:
        ext_id = str(item.get("id") or "").strip()
        title = str(item.get("title") or "").strip()
        if not ext_id or not title:
            return None

        price_val = self._extract_price(item)
        if price_val is None or price_val <= 0:
            return None

        raw_url = str(item.get("url") or "").strip()
        if raw_url.startswith("http"):
            url = raw_url
        elif raw_url:
            url = f"{VINTED_WEB_BASE}/{raw_url.lstrip('/')}"
        else:
            url = f"{VINTED_WEB_BASE}/items/{ext_id}"

        photo = item.get("photo") or {}
        image_url = photo.get("url") or photo.get("full_size_url")
        if not image_url:
            thumbs = photo.get("thumbnails") or []
            if thumbs and isinstance(thumbs[0], dict):
                image_url = thumbs[0].get("url")

        brand = str(item.get("brand_title") or "").strip()
        status_str = str(item.get("status") or "").strip() or None
        size_str = str(item.get("size_title") or "").strip()
        user = item.get("user") or {}
        seller_login = str(user.get("login") or "").strip()

        raw_country = (
            item.get("country_iso_code")
            or item.get("country_code")
            or user.get("country_iso_code")
            or user.get("country_code")
            or user.get("country_title")
            or item.get("country_title")
        )
        raw_city = str(user.get("city") or item.get("city") or "").strip() or None

        loc_label, resolved_code, is_foreign, _ = classify_vinted_origin(
            title=title,
            description_short=brand or None,
            country_code=str(raw_country) if raw_country else None,
            city=raw_city,
            allowed_countries=allowed_countries,
        )

        desc_parts = []
        if brand:
            desc_parts.append(f"Marke: {brand}")
        if size_str:
            desc_parts.append(f"Größe: {size_str}")
        if seller_login:
            desc_parts.append(f"Verkäufer: {seller_login}")
        description_short = " · ".join(desc_parts) or None

        currency = "EUR"
        price_obj = item.get("price")
        if isinstance(price_obj, dict) and price_obj.get("currency_code"):
            currency = str(price_obj["currency_code"])
        elif item.get("currency"):
            currency = str(item["currency"])

        return RawListing(
            platform="vinted",
            external_id=ext_id,
            title=title[:300],
            price=price_val,
            currency=currency,
            description_short=description_short,
            location=loc_label,
            condition=status_str,
            shipping_available=True,
            url=url,
            image_url=image_url,
            country_code=resolved_code,
            is_foreign=is_foreign,
            is_auction=False,
        )

    @staticmethod
    def _extract_price(item: dict[str, Any]) -> float | None:
        for key in ("price", "total_item_price", "price_numeric"):
            val = item.get(key)
            if isinstance(val, dict):
                val = val.get("amount")
            if val is not None:
                try:
                    return round(float(str(val).replace(",", ".")), 2)
                except ValueError:
                    continue
        return None
