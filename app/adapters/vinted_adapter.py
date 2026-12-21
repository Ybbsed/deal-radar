from __future__ import annotations

import logging
import random
import time
from typing import Any, TYPE_CHECKING
from urllib.parse import parse_qsl, urlencode, urlparse

import httpx

from app.adapters.base import BasePlatformAdapter, RawListing, ScanResult

if TYPE_CHECKING:
    from app.models import SearchProfile

logger = logging.getLogger(__name__)

VINTED_BASE = "https://www.vinted.at"
VINTED_API_CATALOG = f"{VINTED_BASE}/api/v2/catalog/items"

VINTED_HEADERS = {
    "Accept": "application/json, text/plain, */*",
    "Accept-Language": "de-AT,de;q=0.9,en;q=0.8",
    "Referer": f"{VINTED_BASE}/catalog",
    "Origin": VINTED_BASE,
}


def _create_vinted_session(timeout_sec: float):
    """
    Nutzt bevorzugt curl_cffi (echter Chrome-TLS-Fingerprint gegen Cloudflare/Datadome).
    Faellt auf httpx zurueck, falls curl_cffi noch nicht installiert ist.
    """
    try:
        from curl_cffi import requests as cffi_requests

        return cffi_requests.Session(impersonate="chrome", timeout=timeout_sec), "curl_cffi"
    except ImportError:
        logger.warning(
            "curl_cffi nicht installiert (pip install curl_cffi) - nutze httpx-Fallback fuer Vinted."
        )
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
    Liest oeffentliche Inserate von vinted.at ueber die interne Katalog-API
    (/api/v2/catalog/items) mit automatischem Session-Cookie-Warmup und Chrome-TLS-Impersonation.
    - Unterstuetzt kommagetrennte `keywords` (splittet sauber, dedupliziert per external_id).
    - Bei 401/403/429 wird einmalig ein frisches Session-Cookie geholt; blockt Cloudflare
      weiterhin, wird sauber `status='blocked'` zurueckgegeben (kein Crash).
    """

    platform_name = "vinted"

    def __init__(
        self,
        timeout_sec: float = 15.0,
        per_page: int = 24,
        max_keywords_per_run: int = 8,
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
        try:
            resp = session.get(f"{VINTED_BASE}/", headers={"Accept": "text/html,application/xhtml+xml"})
            return getattr(resp, "status_code", 0) in (200, 301, 302, 304)
        except Exception as exc:
            logger.debug("Vinted Cookie-Warmup fehlgeschlagen: %s", exc)
            return False

    def _build_api_params(self, profile: "SearchProfile", keyword: str | None, page: int) -> dict[str, Any]:
        params: dict[str, Any] = {
            "page": page,
            "per_page": self.per_page,
            "order": "newest_first",
        }
        # Falls eine direkte Vinted-Katalog-URL im Profil hinterlegt ist, deren Filter uebernehmen
        if profile.query_url and profile.query_url.strip():
            parsed = urlparse(profile.query_url.strip())
            for k, v in parse_qsl(parsed.query, keep_blank_values=True):
                if k in ("catalog_ids[]", "catalog[]", "brand_ids[]", "status_ids[]", "search_text"):
                    params[k] = v

        if keyword:
            params["search_text"] = keyword
        if profile.min_price is not None:
            params["price_from"] = int(profile.min_price)
        if profile.max_price is not None:
            params["price_to"] = int(profile.max_price)
        return params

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
            # Bei sehr vielen Keywords rotieren wir sanft pro Tick, um Cloudflare/Rate-Limits zu schonen
            if len(kw_list) > self.max_keywords_per_run and not is_baseline:
                offset = (scan_tick * self.max_keywords_per_run) % len(kw_list)
                rotated = kw_list[offset:] + kw_list[:offset]
                keywords = rotated[: self.max_keywords_per_run]
            else:
                keywords = kw_list[: self.max_keywords_per_run]

        collected: list[RawListing] = []
        seen_ids: set[str] = set()
        session, engine_name = _create_vinted_session(self.timeout_sec)

        try:
            self._warmup_cookies(session)

            for idx, kw in enumerate(keywords):
                if idx > 0:
                    time.sleep(random.uniform(*self.request_delay_range))

                params = self._build_api_params(profile, kw, page=1)
                url = f"{VINTED_API_CATALOG}?{urlencode(params, doseq=True)}"
                resp = session.get(url, headers=VINTED_HEADERS)
                status_code = getattr(resp, "status_code", 0)

                # Bei abgelaufenem Cookie 1x neu aufwaermen & wiederholen
                if status_code == 401:
                    time.sleep(1.0)
                    self._warmup_cookies(session)
                    resp = session.get(url, headers=VINTED_HEADERS)
                    status_code = getattr(resp, "status_code", 0)

                if status_code in (401, 403, 429):
                    return ScanResult(
                        listings=collected,
                        is_complete=False,
                        status="blocked",
                        error_message=f"Vinted HTTP {status_code} ({engine_name}) bei Keyword={kw!r}",
                    )
                if status_code >= 400:
                    return ScanResult(
                        listings=collected,
                        is_complete=False,
                        status="error",
                        error_message=f"Vinted HTTP {status_code} bei Keyword={kw!r}",
                    )

                try:
                    payload = resp.json()
                except Exception:
                    return ScanResult(
                        listings=collected,
                        is_complete=False,
                        status="blocked",
                        error_message="Vinted lieferte kein JSON (vermutlich Cloudflare-Challenge).",
                    )

                items = payload.get("items") or []
                for raw_item in items:
                    parsed = self._convert_item(raw_item)
                    if parsed and parsed.external_id not in seen_ids:
                        seen_ids.add(parsed.external_id)
                        collected.append(parsed)

            return ScanResult(
                listings=collected,
                # Bei Vinted-Teilscans (Seite 1 / Keyword-Rotation) lieber nicht aggressiv sold-markieren
                is_complete=False,
                status="ok",
            )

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

    def _convert_item(self, item: dict[str, Any]) -> RawListing | None:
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
            url = f"{VINTED_BASE}/{raw_url.lstrip('/')}"
        else:
            url = f"{VINTED_BASE}/items/{ext_id}"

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
            location="Vinted Versand (AT/EU)",
            condition=status_str,
            shipping_available=True,
            url=url,
            image_url=image_url,
            is_auction=False,
        )

    @staticmethod
    def _extract_price(item: dict[str, Any]) -> float | None:
        # Neuere Vinted API: {"price": {"amount": "15.0", "currency_code": "EUR"}} oder "total_item_price"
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
