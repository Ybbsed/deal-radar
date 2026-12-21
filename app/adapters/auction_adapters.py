from __future__ import annotations

import hashlib
import html as html_lib
import json
import logging
import random
import re
import time
from datetime import datetime, timedelta, timezone
from typing import Any, TYPE_CHECKING
from urllib.parse import urljoin, urlencode

import httpx
from bs4 import BeautifulSoup

from app.adapters.base import (
    BasePlatformAdapter,
    RawListing,
    ScanResult,
    compute_effective_price,
)

if TYPE_CHECKING:
    from app.models import SearchProfile

logger = logging.getLogger(__name__)

DEFAULT_AUCTION_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/131.0.0.0 Safari/537.36"
    ),
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,application/json,*/*;q=0.8",
    "Accept-Language": "de-AT,de;q=0.9,en;q=0.8",
}

DE_DATE_RE = re.compile(r"(\d{1,2})\.(\d{1,2})\.(\d{4})(?:[,\s\-]+(\d{1,2}):(\d{2}))?")
REL_TIME_RE = re.compile(
    r"(?:(\d+)\s*(?:Tage|Tag|Tg\.?|T\b))?[,\s]*"
    r"(?:(\d+)\s*(?:Stunden|Std\.?|h\b))?[,\s]*"
    r"(?:(\d+)\s*(?:Minuten|Min\.?|m\b))?",
    re.IGNORECASE,
)
BIDS_RE = re.compile(r"(\d+)\s*(?:Gebote|Gebot|Bids?)", re.IGNORECASE)
EURO_ALL_RE = re.compile(
    r"(?:€|EUR)\s*([\d\.]+(?:,\d{1,2})?)|([\d\.]+(?:,\d{1,2})?)\s*(?:€|EUR)",
    re.IGNORECASE,
)


def _str_to_float(raw: str) -> float | None:
    if not raw:
        return None
    s = raw.strip()
    if "," in s and "." in s:
        s = s.replace(".", "").replace(",", ".")
    elif "," in s:
        s = s.replace(",", ".")
    elif s.count(".") == 1 and len(s.split(".")[1]) == 3:
        s = s.replace(".", "")
    try:
        val = round(float(s), 2)
        return val if val >= 0 else None
    except ValueError:
        return None


def parse_euro_amount(text: str | None, prefer_last: bool = False, require_currency: bool = False) -> float | None:
    if not text:
        return None
    matches = [m.group(1) or m.group(2) for m in EURO_ALL_RE.finditer(text)]
    nums = [v for v in (_str_to_float(x) for x in matches) if v is not None]
    if nums:
        return nums[-1] if prefer_last else nums[0]
    if require_currency:
        return None
    cleaned = re.sub(r"[^\d,\.]", "", text)
    return _str_to_float(cleaned) if cleaned else None


def parse_auction_end_time(text: str | int | float | None) -> datetime | None:
    if text is None:
        return None

    # 1) Unix-Timestamp (Sekunden oder Millisekunden)
    if isinstance(text, (int, float)) and text > 1_000_000_000:
        ts = float(text) / 1000.0 if text > 10_000_000_000 else float(text)
        try:
            return datetime.fromtimestamp(ts, tz=timezone.utc)
        except (ValueError, OSError):
            return None

    s = str(text).strip()
    if not s:
        return None

    if s.isdigit() and len(s) >= 10:
        ts = int(s)
        ts_f = ts / 1000.0 if ts > 10_000_000_000 else float(ts)
        try:
            return datetime.fromtimestamp(ts_f, tz=timezone.utc)
        except (ValueError, OSError):
            pass

    # 2) ISO-8601
    try:
        iso_candidate = s.replace("Z", "+00:00")
        if "T" in iso_candidate or re.match(r"^\d{4}-\d{2}-\d{2}", iso_candidate):
            dt = datetime.fromisoformat(iso_candidate)
            return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
    except ValueError:
        pass

    # 3) Deutsches Datumsformat "23.12.2026 16:59"
    m_de = DE_DATE_RE.search(s)
    if m_de:
        day, month, year = int(m_de.group(1)), int(m_de.group(2)), int(m_de.group(3))
        hour = int(m_de.group(4)) if m_de.group(4) else 12
        minute = int(m_de.group(5)) if m_de.group(5) else 0
        try:
            cet = timezone(timedelta(hours=1))
            return datetime(year, month, day, hour, minute, tzinfo=cet).astimezone(timezone.utc)
        except ValueError:
            pass

    # 4) Relative Restzeit
    if any(unit in s.lower() for unit in ("tag", "std", "min", "tg", "restzeit", "noch ")):
        for m_rel in REL_TIME_RE.finditer(s):
            if any(m_rel.groups()):
                days = int(m_rel.group(1) or 0)
                hours = int(m_rel.group(2) or 0)
                mins = int(m_rel.group(3) or 0)
                if days or hours or mins:
                    return datetime.now(timezone.utc) + timedelta(days=days, hours=hours, minutes=mins)

    return None


def _http_request_resilient(
    method: str,
    url: str,
    *,
    timeout_sec: float = 20.0,
    extra_headers: dict[str, str] | None = None,
    json_body: dict[str, Any] | None = None,
) -> tuple[int, str, str]:
    headers = dict(DEFAULT_AUCTION_HEADERS)
    if extra_headers:
        headers.update(extra_headers)
    method_u = method.upper()
    try:
        from curl_cffi import requests as cffi_requests

        with cffi_requests.Session(impersonate="chrome", timeout=timeout_sec) as s:
            if method_u == "POST":
                r = s.post(url, headers=headers, json=json_body)
            else:
                r = s.get(url, headers=headers)
            return int(r.status_code), str(r.text), str(r.url)
    except ImportError:
        with httpx.Client(headers=headers, timeout=timeout_sec, follow_redirects=True) as client:
            if method_u == "POST":
                r = client.post(url, json=json_body)
            else:
                r = client.get(url)
            return int(r.status_code), str(r.text), str(r.url)


def _http_get_resilient(
    url: str,
    timeout_sec: float = 20.0,
    extra_headers: dict[str, str] | None = None,
) -> tuple[int, str, str]:
    return _http_request_resilient("GET", url, timeout_sec=timeout_sec, extra_headers=extra_headers)


def _strip_html(raw: str | None) -> str:
    if not raw:
        return ""
    if "<" in raw and ">" in raw:
        return BeautifulSoup(raw, "html.parser").get_text(" ", strip=True)
    return str(raw).strip()


class BaseAuctionAdapter(BasePlatformAdapter):
    platform_name: str = "auction"
    base_url: str = ""
    default_buyer_premium_pct: float = 18.0
    default_vat_pct: float = 20.0
    default_shipping_available: bool = False
    default_location: str = "Österreich (Abholung)"
    item_url_keywords: tuple[str, ...] = ("/lot", "/posten", "/position", "/auktion", "/item", "/object", "/los")

    def __init__(self, timeout_sec: float = 20.0, request_delay_range: tuple[float, float] = (0.4, 0.85)):
        self.timeout_sec = timeout_sec
        self.request_delay_range = request_delay_range

    @staticmethod
    def split_keywords(raw_keywords: str | None) -> list[str]:
        if not raw_keywords:
            return []
        parts = [kw.strip() for kw in raw_keywords.split(",") if kw.strip()]
        seen: set[str] = set()
        out: list[str] = []
        for kw in parts:
            if kw.lower() not in seen:
                seen.add(kw.lower())
                out.append(kw)
        return out

    @staticmethod
    def matches_any_keyword(text: str, keywords: list[str]) -> bool:
        if not keywords:
            return True
        low = text.lower()
        for kw in keywords:
            k = kw.lower().strip()
            if not k:
                continue
            if len(k) <= 3 and k.isalpha():
                if re.search(rf"\b{re.escape(k)}\b", low):
                    return True
            elif k in low:
                return True
        return False

    def build_search_url(self, profile: "SearchProfile", keyword: str | None) -> str:
        if profile.query_url and profile.query_url.strip():
            return profile.query_url.strip()
        return self.base_url

    def make_auction_listing(
        self,
        *,
        external_id: str,
        title: str,
        bid_price: float,
        url: str,
        description_short: str | None = None,
        location: str | None = None,
        image_url: str | None = None,
        ends_at: datetime | None = None,
        bid_count: int | None = None,
        shipping_available: bool | None = None,
        buyer_premium_pct: float | None = None,
        vat_pct: float | None = None,
    ) -> RawListing:
        prem = self.default_buyer_premium_pct if buyer_premium_pct is None else buyer_premium_pct
        vat = self.default_vat_pct if vat_pct is None else vat_pct
        eff = compute_effective_price(bid_price, prem, vat)
        return RawListing(
            platform=self.platform_name,
            external_id=str(external_id)[:120],
            title=title.strip()[:300],
            price=round(float(bid_price), 2),
            currency="EUR",
            description_short=(description_short or "").strip()[:1000] or None,
            location=location or self.default_location,
            condition="Auktion / Liquidierung",
            shipping_available=self.default_shipping_available if shipping_available is None else shipping_available,
            url=url,
            image_url=image_url,
            is_auction=True,
            ends_at=ends_at,
            bid_count=bid_count,
            buyer_premium_pct=prem,
            vat_pct=vat,
            effective_price=eff,
        )

    def fetch_listings(
        self,
        profile: "SearchProfile",
        *,
        is_baseline: bool = False,
        scan_tick: int = 0,
    ) -> ScanResult:
        kw_list = self.split_keywords(profile.keywords)
        keywords: list[str | None] = kw_list[:6] if kw_list else [None]
        if profile.query_url and not kw_list:
            keywords = [None]

        collected: list[RawListing] = []
        seen_ids: set[str] = set()

        try:
            for idx, kw in enumerate(keywords):
                if idx > 0:
                    time.sleep(random.uniform(*self.request_delay_range))

                url = self.build_search_url(profile, kw)
                status_code, body, final_url = _http_get_resilient(url, timeout_sec=self.timeout_sec)

                if status_code in (403, 429):
                    return ScanResult(
                        listings=collected,
                        is_complete=False,
                        status="blocked",
                        error_message=f"{self.platform_name} HTTP {status_code} bei {url}",
                    )
                if status_code >= 400:
                    logger.warning("%s HTTP %s fuer %s", self.platform_name, status_code, url)
                    continue

                items = self.parse_response(body, final_url)
                for item in items:
                    if item.external_id not in seen_ids:
                        seen_ids.add(item.external_id)
                        collected.append(item)

            return ScanResult(listings=collected, is_complete=False, status="ok")

        except Exception as exc:
            logger.warning("%s Scan-Fehler fuer Profil #%s: %s", self.platform_name, profile.id, exc)
            return ScanResult(
                listings=collected,
                is_complete=False,
                status="error",
                error_message=str(exc)[:250],
            )

    def parse_response(self, body: str, page_url: str) -> list[RawListing]:
        custom = self.parse_custom(body, page_url)
        if custom:
            return custom

        soup = BeautifulSoup(body, "html.parser")
        ld_items = self._parse_json_ld(soup, page_url)
        if ld_items:
            return ld_items

        return self._parse_generic_html_cards(soup, page_url)

    def parse_custom(self, body: str, page_url: str) -> list[RawListing]:
        return []

    def _parse_json_ld(self, soup: BeautifulSoup, page_url: str) -> list[RawListing]:
        results: list[RawListing] = []
        for script in soup.find_all("script", attrs={"type": "application/ld+json"}):
            raw = script.string or script.get_text() or ""
            if not raw.strip():
                continue
            try:
                data = json.loads(raw)
            except json.JSONDecodeError:
                continue

            nodes = data if isinstance(data, list) else [data]
            expanded: list[dict[str, Any]] = []
            for n in nodes:
                if not isinstance(n, dict):
                    continue
                if n.get("@type") == "ItemList" and isinstance(n.get("itemListElement"), list):
                    for el in n["itemListElement"]:
                        if isinstance(el, dict):
                            expanded.append(el.get("item") if isinstance(el.get("item"), dict) else el)
                elif isinstance(n.get("@graph"), list):
                    expanded.extend([x for x in n["@graph"] if isinstance(x, dict)])
                else:
                    expanded.append(n)

            for obj in expanded:
                otype = str(obj.get("@type") or "").lower()
                if otype not in ("product", "offer", "individualproduct"):
                    continue
                title = str(obj.get("name") or "").strip()
                url = str(obj.get("url") or "").strip()
                if not title or not url:
                    continue
                url = urljoin(page_url, url)

                offers = obj.get("offers") or obj
                if isinstance(offers, list) and offers:
                    offers = offers[0]
                if not isinstance(offers, dict):
                    continue

                price = parse_euro_amount(str(offers.get("price") or offers.get("lowPrice") or ""))
                if price is None or price <= 0:
                    continue

                img = obj.get("image")
                if isinstance(img, list) and img:
                    img = img[0]
                if isinstance(img, dict):
                    img = img.get("url")

                ends_at = parse_auction_end_time(str(offers.get("priceValidUntil") or offers.get("validThrough") or ""))
                ext_id = str(obj.get("sku") or obj.get("productID") or hashlib.sha1(url.encode()).hexdigest()[:16])
                results.append(
                    self.make_auction_listing(
                        external_id=ext_id,
                        title=title,
                        bid_price=price,
                        url=url,
                        description_short=str(obj.get("description") or "")[:500] or None,
                        image_url=urljoin(page_url, str(img)) if img else None,
                        ends_at=ends_at,
                    )
                )
        return results

    def _parse_generic_html_cards(self, soup: BeautifulSoup, page_url: str) -> list[RawListing]:
        results: list[RawListing] = []
        seen_urls: set[str] = set()

        candidates = soup.select(
            "article, .lot, .lot-item, .auction-item, .auction-card, .product-card, "
            ".item-card, .search-result-item, li.auction, tr.auction-row, div[class*='lot'], div[class*='auction']"
        )
        for card in candidates[:120]:
            link = None
            for a in card.find_all("a", href=True):
                href = a["href"].strip()
                if any(k in href.lower() for k in self.item_url_keywords) or len(a.get_text(strip=True)) >= 10:
                    link = a
                    break
            if link is None:
                continue

            full_url = urljoin(page_url, link["href"].strip())
            if full_url in seen_urls or not full_url.startswith("http"):
                continue

            heading = card.find(["h1", "h2", "h3", "h4"])
            title = (heading.get_text(" ", strip=True) if heading else link.get_text(" ", strip=True)).strip()
            if len(title) < 6:
                continue

            card_text = card.get_text(" ", strip=True)
            price = parse_euro_amount(card_text, prefer_last=True, require_currency=True)
            if price is None or price <= 0:
                continue

            seen_urls.add(full_url)
            ends_at = parse_auction_end_time(card_text)
            m_bids = BIDS_RE.search(card_text)
            bid_count = int(m_bids.group(1)) if m_bids else None

            img_tag = card.find("img")
            img_src = None
            if img_tag:
                raw_src = img_tag.get("data-src") or img_tag.get("src")
                if raw_src and not str(raw_src).startswith("data:"):
                    img_src = urljoin(page_url, str(raw_src))

            ext_id = hashlib.sha1(full_url.encode("utf-8")).hexdigest()[:16]
            results.append(
                self.make_auction_listing(
                    external_id=ext_id,
                    title=title,
                    bid_price=price,
                    url=full_url,
                    description_short=card_text[:280],
                    image_url=img_src,
                    ends_at=ends_at,
                    bid_count=bid_count,
                )
            )
        return results


# ==============================================================================
# 1) AURENA.AT (Liest direkt das 4.78MB SSR-HTML von aurena.at/auktionen & /posten!)
# ==============================================================================
class AurenaAdapter(BaseAuctionAdapter):
    platform_name = "aurena"
    base_url = "https://www.aurena.at/auktionen"
    default_buyer_premium_pct = 18.0
    default_vat_pct = 20.0
    default_shipping_available = False
    default_location = "Österreich (Aurena)"

    def fetch_listings(
        self,
        profile: "SearchProfile",
        *,
        is_baseline: bool = False,
        scan_tick: int = 0,
    ) -> ScanResult:
        """
        Aurena liefert komplettes Server-Side-Rendered HTML (4.78 MB auf /auktionen).
        Strategie:
          1) Direkte Extraktion aller Lose aus eingebettetem SSR-JSON (ng-state / serverApp-state / __NEXT_DATA__)
             und /posten/ HTML-Karten auf /posten bzw. /auktionen.
          2) Falls auf /auktionen primaer Auktions-Uebersichtslinks (/auktion/<id>/...) liegen,
             werden automatisch die relevantesten aktiven Auktionen (IT/Elektronik/Werkzeug/Konkurs)
             aufgerufen und deren einzelne Lose (/posten/<id>/...) extrahiert.
        """
        keywords = self.split_keywords(profile.keywords)
        collected: list[RawListing] = []
        seen_ids: set[str] = set()

        start_urls = (
            [profile.query_url.strip()]
            if (profile.query_url and profile.query_url.strip())
            else ["https://www.aurena.at/posten", "https://www.aurena.at/auktionen"]
        )

        try:
            auction_page_links: list[str] = []
            seen_auc_links: set[str] = set()

            for url in start_urls:
                sc, body, final_url = _http_get_resilient(url, timeout_sec=25.0)
                if sc in (403, 429):
                    return ScanResult(listings=collected, is_complete=False, status="blocked", error_message=f"Aurena HTTP {sc}")
                if sc != 200:
                    continue

                # A) Lose direkt aus SSR-JSON oder HTML ziehen
                lots = self._parse_aurena_page(body, final_url)
                for lot in lots:
                    if lot.external_id in seen_ids:
                        continue
                    haystack = f"{lot.title} {lot.description_short or ''}"
                    if keywords and not self.matches_any_keyword(haystack, keywords):
                        continue
                    seen_ids.add(lot.external_id)
                    collected.append(lot)

                # B) Auktions-Links (/auktion/<id>/...) fuer Folgeabruf einsammeln, falls noch wenig Lose
                if len(collected) < 10:
                    for auc_url, auc_title in self._extract_aurena_auction_links(body, final_url):
                        if auc_url in seen_auc_links:
                            continue
                        seen_auc_links.add(auc_url)
                        low_t = auc_title.lower()
                        if any(k in low_t for k in ("edv", "it", "büro", "buero", "elektronik", "technik", "werkzeug", "handel", "lager", "konkurs", "insolvenz", "restposten", "spiel")):
                            auction_page_links.insert(0, auc_url)
                        else:
                            auction_page_links.append(auc_url)

                if len(collected) >= 15:
                    break

            # C) Wenn /auktionen nur Auktions-Karten hatte -> die top 4 relevanten Auktionen oeffnen
            if len(collected) < 10 and auction_page_links:
                for idx, auc_url in enumerate(auction_page_links[:4]):
                    if idx > 0:
                        time.sleep(0.45)
                    sc_a, body_a, final_a = _http_get_resilient(auc_url, timeout_sec=22.0)
                    if sc_a != 200:
                        continue
                    for lot in self._parse_aurena_page(body_a, final_a):
                        if lot.external_id in seen_ids:
                            continue
                        haystack = f"{lot.title} {lot.description_short or ''}"
                        if keywords and not self.matches_any_keyword(haystack, keywords):
                            continue
                        seen_ids.add(lot.external_id)
                        collected.append(lot)

            return ScanResult(listings=collected, is_complete=False, status="ok")

        except Exception as exc:
            logger.warning("Aurena Fehler: %s", exc)
            return ScanResult(listings=collected, is_complete=False, status="error", error_message=str(exc)[:250])

    def _extract_aurena_auction_links(self, body: str, page_url: str) -> list[tuple[str, str]]:
        soup = BeautifulSoup(body, "html.parser")
        out: list[tuple[str, str]] = []
        seen: set[str] = set()
        for a in soup.find_all("a", href=re.compile(r"/auktion/\d+")):
            full = urljoin(page_url, a["href"].strip())
            if full in seen:
                continue
            seen.add(full)
            out.append((full, a.get_text(" ", strip=True)))
        return out

    def _parse_aurena_page(self, body: str, page_url: str) -> list[RawListing]:
        results: list[RawListing] = []
        seen: set[str] = set()
        now_ms = int(datetime.now(timezone.utc).timestamp() * 1000)

        # 1) Eingebettetes SSR-JSON suchen (Angular ng-state / serverApp-state / application/json)
        soup = BeautifulSoup(body, "html.parser")
        for script in soup.find_all("script"):
            sid = (script.get("id") or "").lower()
            stype = (script.get("type") or "").lower()
            if sid in ("ng-state", "serverapp-state", "__next_data__") or "json" in stype:
                raw_txt = script.string or script.get_text() or ""
                if len(raw_txt) < 100:
                    continue
                # Angular Universal ersetzt oft " durch &q;
                cleaned = raw_txt.replace("&q;", '"')
                cleaned = html_lib.unescape(cleaned)
                try:
                    data = json.loads(cleaned)
                except json.JSONDecodeError:
                    continue

                raw_lots: list[dict[str, Any]] = []
                self._collect_aurena_dicts(data, raw_lots)
                for obj in raw_lots:
                    parsed = self._convert_aurena_dict(obj, now_ms, page_url)
                    if parsed and parsed.external_id not in seen:
                        seen.add(parsed.external_id)
                        results.append(parsed)

        if results:
            return results

        # 2) Direkter HTML-Parser fuer /posten/<id>/... Karten im SSR-HTML
        for link in soup.find_all("a", href=re.compile(r"/posten/\d+")):
            href = link.get("href", "").strip()
            full_url = urljoin(page_url, href)
            m_id = re.search(r"/posten/(\d+)", full_url)
            if not m_id:
                continue
            ext_id = m_id.group(1)
            if ext_id in seen:
                continue

            container = link
            for _ in range(5):
                if container.parent is None or container.parent.name in ("body", "html", "main"):
                    break
                container = container.parent
                t_chk = container.get_text(" ", strip=True)
                if "€" in t_chk or "EUR" in t_chk:
                    break

            text = container.get_text(" ", strip=True)
            price = parse_euro_amount(text, prefer_last=True, require_currency=True)
            if price is None or price <= 0:
                continue

            h = container.find(["h2", "h3", "h4", "h5"])
            title = (h.get_text(" ", strip=True) if h else link.get_text(" ", strip=True)).strip()
            if len(title) < 4:
                continue

            seen.add(ext_id)
            ends_at = parse_auction_end_time(text)
            m_bids = BIDS_RE.search(text)
            bid_count = int(m_bids.group(1)) if m_bids else None

            img = container.find("img")
            img_url = None
            if img:
                raw_src = img.get("data-src") or img.get("src")
                if raw_src and not str(raw_src).startswith("data:"):
                    img_url = urljoin(page_url, str(raw_src))

            results.append(
                self.make_auction_listing(
                    external_id=ext_id,
                    title=title,
                    bid_price=price,
                    url=full_url,
                    description_short=text[:260],
                    image_url=img_url,
                    ends_at=ends_at,
                    bid_count=bid_count,
                )
            )
        return results

    def _collect_aurena_dicts(self, node: Any, out: list[dict[str, Any]], depth: int = 0) -> None:
        if depth > 14 or len(out) >= 300:
            return
        if isinstance(node, dict):
            # Aurena Lot-Objekte (lid + sp/hib oder lotId + startPrice/highestBid)
            is_aurena_lot = (
                ("lid" in node and ("sp" in node or "hib" in node or "ld" in node))
                or ("lotId" in node and ("title" in node or "name" in node))
                or ("lotNumber" in node and ("highestBid" in node or "startPrice" in node or "currentBid" in node))
            )
            if is_aurena_lot:
                out.append(node)
                return
            for v in node.values():
                self._collect_aurena_dicts(v, out, depth + 1)
        elif isinstance(node, list):
            for it in node[:300]:
                self._collect_aurena_dicts(it, out, depth + 1)

    def _convert_aurena_dict(self, item: dict[str, Any], now_ms: int, page_url: str) -> RawListing | None:
        lid = item.get("lid") or item.get("lotId") or item.get("id")
        if not lid:
            return None

        et = item.get("et") or item.get("endTime") or item.get("endDate")
        ends_at = parse_auction_end_time(et)
        if ends_at and ends_at < (datetime.now(timezone.utc) - timedelta(minutes=10)):
            return None

        ld = item.get("ld") or {}
        ti_map = ld.get("ti") if isinstance(ld, dict) else None
        de_map = ld.get("de") if isinstance(ld, dict) else None

        title = ""
        if isinstance(ti_map, dict):
            title = str(ti_map.get("de_DE") or ti_map.get("de_AT") or next(iter(ti_map.values()), "")).strip()
        else:
            title = str(item.get("title") or item.get("name") or item.get("headline") or "").strip()
        if not title:
            return None

        desc_raw = ""
        if isinstance(de_map, dict):
            desc_raw = str(de_map.get("de_DE") or de_map.get("de_AT") or next(iter(de_map.values()), ""))
        else:
            desc_raw = str(item.get("description") or "")
        desc_clean = _strip_html(desc_raw)[:500] or None

        hib = item.get("hib") or item.get("highestBid") or item.get("currentBid")
        hib_val = hib.get("val") if isinstance(hib, dict) else (hib.get("amount") if isinstance(hib, dict) else hib)
        sp = item.get("sp") or item.get("startPrice") or item.get("startingBid")
        price_num = hib_val if (hib_val is not None and str(hib_val) not in ("", "0", "0.0")) else sp
        if price_num is None:
            return None
        try:
            bid_price = round(float(str(price_num).replace(",", ".")), 2)
        except ValueError:
            return None
        if bid_price <= 0:
            return None

        bc = item.get("bc") if item.get("bc") is not None else item.get("bidCount")
        bid_count = int(bc) if isinstance(bc, int) else None

        loc = item.get("loc") or item.get("location") or item.get("city") or self.default_location
        if isinstance(loc, dict):
            loc = loc.get("city") or loc.get("name") or self.default_location

        img_url = None
        imgs = item.get("imgs") or item.get("images") or item.get("image") or item.get("imageUrl")
        if isinstance(imgs, list) and imgs:
            first_img = imgs[0]
            if isinstance(first_img, str):
                img_url = first_img if first_img.startswith("http") else f"https://img.aurena.at/{first_img.lstrip('/')}"
            elif isinstance(first_img, dict):
                img_url = first_img.get("url") or first_img.get("src")
        elif isinstance(imgs, str) and imgs:
            img_url = urljoin(page_url, imgs)

        raw_url = str(item.get("url") or "").strip()
        url = urljoin(page_url, raw_url) if raw_url else f"https://www.aurena.at/posten/{lid}/item"

        return self.make_auction_listing(
            external_id=str(lid),
            title=title,
            bid_price=bid_price,
            url=url,
            description_short=desc_clean,
            location=str(loc),
            image_url=img_url,
            ends_at=ends_at,
            bid_count=bid_count,
            shipping_available=bool(item.get("shipping") or item.get("isShipping")),
        )


# ==============================================================================
# 2) KARNER & DECHOW / TROOSTWIJK AUCTIONS (Exakter __NEXT_DATA__ Parser: cents / 100!)
# ==============================================================================
class KarnerDechowAdapter(BaseAuctionAdapter):
    platform_name = "karner_dechow"
    base_url = "https://www.troostwijkauctions.com/de/c/elektronik/computer-und-tablets/537a1666-bb71-4692-9a91-f122dd98ab11"
    default_buyer_premium_pct = 18.0
    default_vat_pct = 20.0
    default_shipping_available = False
    default_location = "AT/EU (Karner & Dechow / Troostwijk)"
    item_url_keywords = ("/de/l/", "/en/l/")

    DEFAULT_CATEGORY_URLS = (
        "https://www.troostwijkauctions.com/de/c/elektronik/computer-und-tablets/537a1666-bb71-4692-9a91-f122dd98ab11",
        "https://www.troostwijkauctions.com/de/c/elektronik/computerspiele-film-und-musik/3c81c539-6b35-495a-b17b-cd89378fcbce",
        "https://www.troostwijkauctions.com/de/c/elektronik/781795f2-6fd0-4076-a88b-fc72154bb620",
        "https://www.troostwijkauctions.com/de/c/werkstattzubehor/werkstatt/44717cf5-e078-4e4c-9c86-bddb15110f33",
    )

    def fetch_listings(
        self,
        profile: "SearchProfile",
        *,
        is_baseline: bool = False,
        scan_tick: int = 0,
    ) -> ScanResult:
        keywords = self.split_keywords(profile.keywords)
        urls = [profile.query_url.strip()] if (profile.query_url and profile.query_url.strip()) else list(self.DEFAULT_CATEGORY_URLS)
        collected: list[RawListing] = []
        seen_ids: set[str] = set()

        try:
            for idx, url in enumerate(urls):
                if idx > 0:
                    time.sleep(0.50)
                status_code, body, final_url = _http_get_resilient(url, timeout_sec=self.timeout_sec)
                if status_code in (403, 429):
                    return ScanResult(listings=collected, is_complete=False, status="blocked", error_message=f"Troostwijk HTTP {status_code}")
                if status_code != 200:
                    logger.warning("Troostwijk HTTP %s fuer %s", status_code, url)
                    continue

                for item in self.parse_custom(body, final_url):
                    if item.external_id in seen_ids:
                        continue
                    haystack = f"{item.title} {item.description_short or ''}"
                    if keywords and not self.matches_any_keyword(haystack, keywords):
                        continue
                    seen_ids.add(item.external_id)
                    collected.append(item)

            return ScanResult(listings=collected, is_complete=False, status="ok")
        except Exception as exc:
            logger.warning("Karner&Dechow/Troostwijk Fehler: %s", exc)
            return ScanResult(listings=collected, is_complete=False, status="error", error_message=str(exc)[:250])

    def parse_custom(self, body: str, page_url: str) -> list[RawListing]:
        """
        Parst exakt `props.pageProps.lotsData.results` aus Troostwijks __NEXT_DATA__:
          - currentBidAmount: {"cents": 1600, "currency": "EUR"} -> 16.00 EUR
          - endDate: Unix-Timestamp in Sekunden
          - urlSlug / displayId -> https://www.troostwijkauctions.com/de/l/<urlSlug>
        """
        soup = BeautifulSoup(body, "html.parser")
        script = soup.find("script", id="__NEXT_DATA__")
        if not script or not script.string:
            return []

        try:
            data = json.loads(script.string)
        except json.JSONDecodeError:
            return []

        lots_list = (
            data.get("props", {})
            .get("pageProps", {})
            .get("lotsData", {})
            .get("results", [])
        )
        if not isinstance(lots_list, list):
            return []

        results: list[RawListing] = []
        seen: set[str] = set()
        for obj in lots_list:
            if not isinstance(obj, dict):
                continue
            status = str(obj.get("biddingStatus") or "").upper()
            if status and status not in ("BIDDING_OPEN", "OPEN", "UPCOMING"):
                continue

            title = str(obj.get("title") or "").strip()
            if not title:
                continue

            # Preis liegt in CENTS vor: {"cents": 1600, "currency": "EUR"}
            bid_obj = obj.get("currentBidAmount") or obj.get("openingBidAmount") or obj.get("startingBidAmount")
            bid_price: float | None = None
            if isinstance(bid_obj, dict):
                if bid_obj.get("cents") is not None:
                    bid_price = round(float(bid_obj["cents"]) / 100.0, 2)
                elif bid_obj.get("amount") is not None:
                    bid_price = round(float(bid_obj["amount"]), 2)
            elif isinstance(bid_obj, (int, float)):
                bid_price = round(float(bid_obj), 2)

            if bid_price is None or bid_price <= 0:
                continue

            ext_id = str(obj.get("displayId") or obj.get("id") or "").strip()
            if not ext_id or ext_id in seen:
                continue
            seen.add(ext_id)

            slug = str(obj.get("urlSlug") or "").strip()
            if slug.startswith("http"):
                url = slug
            elif slug.startswith("/"):
                url = f"https://www.troostwijkauctions.com{slug}"
            elif slug:
                url = f"https://www.troostwijkauctions.com/de/l/{slug}"
            else:
                url = f"https://www.troostwijkauctions.com/de/l/{ext_id}"

            ends_at = parse_auction_end_time(obj.get("endDate"))
            bids_count = obj.get("bidsCount")
            bid_int = int(bids_count) if isinstance(bids_count, int) else None

            img = obj.get("image")
            img_url = img.get("url") if isinstance(img, dict) else (str(img) if isinstance(img, str) else None)

            loc_raw = obj.get("location")
            loc_str = self.default_location
            if isinstance(loc_raw, dict):
                city = str(loc_raw.get("city") or "").strip()
                country = str(loc_raw.get("country") or loc_raw.get("countryCode") or "").strip()
                combined = ", ".join(p for p in (city, country) if p)
                if combined:
                    loc_str = combined
            elif isinstance(loc_raw, str) and loc_raw.strip():
                loc_str = loc_raw.strip()

            desc = _strip_html(str(obj.get("description") or ""))[:400] or None

            results.append(
                self.make_auction_listing(
                    external_id=ext_id,
                    title=title,
                    bid_price=bid_price,
                    url=url,
                    description_short=desc,
                    location=loc_str,
                    image_url=img_url,
                    ends_at=ends_at,
                    bid_count=bid_int,
                )
            )
        return results


# ==============================================================================
# 3) DOROTHEUM ONLINE-AUKTIONEN (Verifiziert: /de/aktuelle-auktionen/ -> /de/a/<id>/ -> /de/l/<id>/)
# ==============================================================================
class DorotheumAdapter(BaseAuctionAdapter):
    platform_name = "dorotheum"
    base_url = "https://www.dorotheum.com/de/aktuelle-auktionen/"
    default_buyer_premium_pct = 22.0
    default_vat_pct = 0.0
    default_shipping_available = True
    default_location = "Wien / Österreich (Dorotheum)"
    item_url_keywords = ("/de/l/", "/en/l/")

    def fetch_listings(
        self,
        profile: "SearchProfile",
        *,
        is_baseline: bool = False,
        scan_tick: int = 0,
    ) -> ScanResult:
        keywords = self.split_keywords(profile.keywords)
        collected: list[RawListing] = []
        seen_ids: set[str] = set()

        try:
            if profile.query_url and profile.query_url.strip():
                sc, body, final_url = _http_get_resilient(profile.query_url.strip(), timeout_sec=self.timeout_sec)
                if sc == 200:
                    collected = self.parse_custom(body, final_url)
                return ScanResult(listings=collected, is_complete=False, status="ok")

            sc, cal_body, cal_url = _http_get_resilient(self.base_url, timeout_sec=self.timeout_sec)
            if sc != 200:
                return ScanResult(listings=[], is_complete=False, status="error", error_message=f"Dorotheum HTTP {sc}")

            soup = BeautifulSoup(cal_body, "html.parser")
            auction_urls: list[str] = []
            seen_aucs: set[str] = set()

            for a in soup.find_all("a", href=re.compile(r"/de/a/\d+")):
                full_a = urljoin(cal_url, a["href"].strip())
                if full_a in seen_aucs:
                    continue
                seen_aucs.add(full_a)
                txt = (a.get_text(" ", strip=True) + " " + (a.parent.get_text(" ", strip=True) if a.parent else "")).lower()
                if any(w in txt for w in ("online", "uhr", "technik", "kamera", "foto", "spielzeug", "münz", "design", "elektronik", "schmuck")):
                    auction_urls.insert(0, full_a)
                else:
                    auction_urls.append(full_a)

            for idx, auc_url in enumerate(auction_urls[:5]):
                if idx > 0:
                    time.sleep(0.45)
                sc_a, body_a, final_a = _http_get_resilient(auc_url, timeout_sec=self.timeout_sec)
                if sc_a != 200:
                    continue
                for item in self.parse_custom(body_a, final_a):
                    if item.external_id in seen_ids:
                        continue
                    haystack = f"{item.title} {item.description_short or ''}"
                    if keywords and not self.matches_any_keyword(haystack, keywords):
                        continue
                    seen_ids.add(item.external_id)
                    collected.append(item)

            return ScanResult(listings=collected, is_complete=False, status="ok")
        except Exception as exc:
            logger.warning("Dorotheum Fehler: %s", exc)
            return ScanResult(listings=collected, is_complete=False, status="error", error_message=str(exc)[:250])

    def parse_custom(self, body: str, page_url: str) -> list[RawListing]:
        soup = BeautifulSoup(body, "html.parser")
        results: list[RawListing] = []
        seen: set[str] = set()

        for link in soup.find_all("a", href=re.compile(r"/de/l/\d+")):
            href = link.get("href", "").strip()
            full_url = urljoin(page_url, href)
            m_id = re.search(r"/de/l/(\d+)", full_url)
            if not m_id:
                continue
            ext_id = m_id.group(1)
            if ext_id in seen:
                continue

            container = link
            for _ in range(6):
                if container.parent is None or container.parent.name in ("body", "html", "main"):
                    break
                container = container.parent
                t_chk = container.get_text(" ", strip=True)
                if "EUR" in t_chk or "€" in t_chk:
                    break

            text = container.get_text(" ", strip=True)
            price = parse_euro_amount(text, prefer_last=True, require_currency=True)
            if price is None or price <= 0:
                continue

            # Titel aus Heading, Link oder img alt ziehen
            h = container.find(["h2", "h3", "h4", "h5"])
            title = (h.get_text(" ", strip=True) if h else link.get_text(" ", strip=True)).strip()
            img = container.find("img")
            if len(title) < 4 and img and img.get("alt"):
                title = str(img.get("alt")).strip()
            if len(title) < 4:
                continue

            seen.add(ext_id)
            ends_at = parse_auction_end_time(text)

            img_url = None
            if img:
                raw_src = img.get("data-src") or img.get("src")
                if raw_src and not str(raw_src).startswith("data:"):
                    img_url = urljoin(page_url, str(raw_src))

            results.append(
                self.make_auction_listing(
                    external_id=ext_id,
                    title=title,
                    bid_price=price,
                    url=full_url,
                    description_short=text[:260],
                    image_url=img_url,
                    ends_at=ends_at,
                )
            )
        return results


# ==============================================================================
# 4) ZOLL-AUKTION.DE (Verifiziert: 36+ Treffer, 0% Gebuehren!)
# ==============================================================================
class ZollAuktionAdapter(BaseAuctionAdapter):
    platform_name = "zoll_auktion"
    base_url = "https://www.zoll-auktion.de/auktion/auktionsuebersicht.php"
    default_buyer_premium_pct = 0.0
    default_vat_pct = 0.0
    default_shipping_available = True
    default_location = "Zoll-Auktion (0 % Gebühren)"
    item_url_keywords = ("/auktion/produkt/", "auktion.php?id=")

    DEFAULT_CATEGORY_URLS = (
        "https://www.zoll-auktion.de/auktion/kategorie/Computer/206",
        "https://www.zoll-auktion.de/auktion/kategorie/Elektronik/1130",
        "https://www.zoll-auktion.de/auktion/kategorie/Werkzeuge_Maschinen/196",
    )

    def build_search_url(self, profile: "SearchProfile", keyword: str | None) -> str:
        if profile.query_url and profile.query_url.strip():
            return profile.query_url.strip()
        if keyword:
            return f"{self.base_url}?{urlencode({'n2': keyword, 'n1[]': '0', 'n0': 'search'})}"
        return self.DEFAULT_CATEGORY_URLS[0]

    def fetch_listings(
        self,
        profile: "SearchProfile",
        *,
        is_baseline: bool = False,
        scan_tick: int = 0,
    ) -> ScanResult:
        res = super().fetch_listings(profile, is_baseline=is_baseline, scan_tick=scan_tick)
        if res.listings or profile.query_url:
            return res

        keywords = self.split_keywords(profile.keywords)
        collected: list[RawListing] = []
        seen_ids: set[str] = set()
        for idx, cat_url in enumerate(self.DEFAULT_CATEGORY_URLS):
            if idx > 0:
                time.sleep(0.45)
            status_code, body, final_url = _http_get_resilient(cat_url, timeout_sec=self.timeout_sec)
            if status_code != 200:
                continue
            for item in self.parse_response(body, final_url):
                haystack = f"{item.title} {item.description_short or ''}"
                if keywords and not self.matches_any_keyword(haystack, keywords):
                    continue
                if item.external_id not in seen_ids:
                    seen_ids.add(item.external_id)
                    collected.append(item)
        return ScanResult(listings=collected, is_complete=False, status="ok")

    def parse_custom(self, body: str, page_url: str) -> list[RawListing]:
        soup = BeautifulSoup(body, "html.parser")
        results: list[RawListing] = []
        seen: set[str] = set()

        for link in soup.find_all("a", href=re.compile(r"/auktion/produkt/|auktion\.php\?id=")):
            href = link.get("href", "").strip()
            full_url = urljoin(page_url, href)
            if full_url in seen:
                continue

            container = link
            for _ in range(6):
                parent = container.parent
                if parent is None or parent.name in ("body", "html", "ul", "table", "main"):
                    break
                container = parent
                txt_check = container.get_text(" ", strip=True)
                if "EUR" in txt_check or "€" in txt_check:
                    break

            title = link.get_text(" ", strip=True)
            if len(title) < 4:
                h = container.find(["h2", "h3", "h4", "strong"])
                title = h.get_text(" ", strip=True) if h else ""
            if len(title) < 4:
                continue

            text = container.get_text(" ", strip=True)
            price = parse_euro_amount(text, prefer_last=True, require_currency=True)
            if price is None or price <= 0:
                continue

            seen.add(full_url)
            m_id = re.search(r"(?:/produkt/[^/]+/|id=)(\d+)", full_url)
            ext_id = m_id.group(1) if m_id else hashlib.sha1(full_url.encode()).hexdigest()[:16]
            ends_at = parse_auction_end_time(text)
            m_bids = BIDS_RE.search(text)
            bid_count = int(m_bids.group(1)) if m_bids else None
            shipping_ok = "nur abholung" not in text.lower()

            img = container.find("img")
            img_url = None
            if img:
                raw_src = img.get("data-src") or img.get("src")
                if raw_src and not str(raw_src).startswith("data:"):
                    img_url = urljoin(page_url, str(raw_src))

            results.append(
                self.make_auction_listing(
                    external_id=ext_id,
                    title=title,
                    bid_price=price,
                    url=full_url,
                    description_short=text[:260],
                    image_url=img_url,
                    ends_at=ends_at,
                    bid_count=bid_count,
                    shipping_available=shipping_ok,
                )
            )
        return results


# ==============================================================================
# 5) JUSTIZ-AUKTION.DE (Verifiziert: 13+ Treffer, 0% Gebuehren!)
# ==============================================================================
class JustizAuktionAdapter(BaseAuctionAdapter):
    platform_name = "justiz_auktion"
    base_url = "https://www.justiz-auktion.de/categories.php?category=Elektronik&parent=1847"
    default_buyer_premium_pct = 0.0
    default_vat_pct = 0.0
    default_shipping_available = True
    default_location = "Justiz-Auktion (0 % Gebühren)"

    DEFAULT_URLS = (
        "https://www.justiz-auktion.de/categories.php?category=Elektronik&parent=1847",
        "https://www.justiz-auktion.de/Werkzeuge-Maschinen~1857",
        "https://www.justiz-auktion.de/Uhren-Schmuck~1855",
    )

    BUTTON_LABELS = {"details", "mehr", "zur auktion", "bieten", "jetzt bieten", "ansehen"}

    def fetch_listings(
        self,
        profile: "SearchProfile",
        *,
        is_baseline: bool = False,
        scan_tick: int = 0,
    ) -> ScanResult:
        keywords = self.split_keywords(profile.keywords)
        urls = [profile.query_url.strip()] if (profile.query_url and profile.query_url.strip()) else list(self.DEFAULT_URLS)
        collected: list[RawListing] = []
        seen_ids: set[str] = set()

        try:
            for idx, url in enumerate(urls):
                if idx > 0:
                    time.sleep(0.45)
                status_code, body, final_url = _http_get_resilient(url, timeout_sec=self.timeout_sec)
                if status_code in (403, 429):
                    return ScanResult(listings=collected, is_complete=False, status="blocked", error_message=f"Justiz HTTP {status_code}")
                if status_code != 200:
                    continue

                for item in self.parse_custom(body, final_url):
                    if item.external_id in seen_ids:
                        continue
                    haystack = f"{item.title} {item.description_short or ''}"
                    if keywords and not self.matches_any_keyword(haystack, keywords):
                        continue
                    seen_ids.add(item.external_id)
                    collected.append(item)

            return ScanResult(listings=collected, is_complete=False, status="ok")
        except Exception as exc:
            logger.warning("Justiz-Auktion Fehler: %s", exc)
            return ScanResult(listings=collected, is_complete=False, status="error", error_message=str(exc)[:250])

    @classmethod
    def _extract_justiz_title(cls, container: Any, link: Any, full_url: str) -> str:
        for h in container.find_all(["h2", "h3", "h4", "h5"]):
            txt = h.get_text(" ", strip=True)
            if len(txt) >= 5 and txt.lower() not in cls.BUTTON_LABELS:
                return txt
        for a in container.find_all("a", href=True):
            txt = a.get_text(" ", strip=True)
            if len(txt) >= 5 and txt.lower() not in cls.BUTTON_LABELS:
                return txt
        slug = full_url.rstrip("/").split("/")[-1].split("?")[0]
        slug = re.sub(r"-[0-9]{5,7}$", "", slug).replace("-", " ").strip()
        return slug

    def parse_custom(self, body: str, page_url: str) -> list[RawListing]:
        soup = BeautifulSoup(body, "html.parser")
        results: list[RawListing] = []
        seen: set[str] = set()

        for link in soup.find_all("a", href=re.compile(r"-[0-9]{5,7}(?:$|\?)")):
            href = link.get("href", "").strip()
            if any(skip in href.lower() for skip in ("auktion_gebote", "auktion_drucken", "login", "register")):
                continue
            full_url = urljoin(page_url, href)
            if full_url in seen:
                continue

            container = link
            for _ in range(6):
                parent = container.parent
                if parent is None or parent.name in ("body", "html", "main"):
                    break
                container = parent
                t_check = container.get_text(" ", strip=True)
                if "€" in t_check and ("Restzeit" in t_check or "Startgebot" in t_check or "Gebot" in t_check):
                    break

            text = container.get_text(" ", strip=True)
            price = parse_euro_amount(text, prefer_last=True, require_currency=True)
            if price is None or price <= 0:
                continue

            title = self._extract_justiz_title(container, link, full_url)
            if not title or len(title) < 5 or title.lower() in self.BUTTON_LABELS:
                continue

            seen.add(full_url)
            m_id = re.search(r"-([0-9]{5,7})(?:$|\?)", full_url)
            ext_id = m_id.group(1) if m_id else hashlib.sha1(full_url.encode()).hexdigest()[:16]

            ends_at = parse_auction_end_time(text)
            m_bids = BIDS_RE.search(text)
            bid_count = int(m_bids.group(1)) if m_bids else None

            loc = self.default_location
            m_loc = re.search(r"(\d{4,5}\s+[A-ZÄÖÜ][A-Za-zÄÖÜäöüß\-\s]{2,28})", text)
            if m_loc:
                loc = m_loc.group(1).strip()

            shipping_ok = "versand" in text.lower() and "kein versand" not in text.lower()

            img = container.find("img")
            img_url = None
            if img:
                raw_src = img.get("data-src") or img.get("src")
                if raw_src and not str(raw_src).startswith("data:"):
                    img_url = urljoin(page_url, str(raw_src))

            results.append(
                self.make_auction_listing(
                    external_id=ext_id,
                    title=title,
                    bid_price=price,
                    url=full_url,
                    description_short=text[:280],
                    location=loc,
                    image_url=img_url,
                    ends_at=ends_at,
                    bid_count=bid_count,
                    shipping_available=shipping_ok,
                )
            )
        return results
