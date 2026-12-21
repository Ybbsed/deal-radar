from __future__ import annotations

import hashlib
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

PRICE_RE = re.compile(r"(?:EUR|€)?\s*(\d{1,3}(?:\.\d{3})*(?:,\d{2})?|\d+(?:[\.,]\d{1,2})?)\s*(?:€|EUR)?", re.IGNORECASE)
DE_DATE_RE = re.compile(r"(\d{1,2})\.(\d{1,2})\.(\d{4})(?:[,\s]+(\d{1,2}):(\d{2}))?")
REL_TIME_RE = re.compile(
    r"(?:(\d+)\s*(?:T|Tg|Tag|Tage|d))?\s*(?:(\d+)\s*(?:Std|Stunden|h))?\s*(?:(\d+)\s*(?:Min|Minuten|m))?",
    re.IGNORECASE,
)
BIDS_RE = re.compile(r"(\d+)\s*(?:Gebot|Gebote|Bids?)", re.IGNORECASE)


def parse_euro_amount(text: str | None) -> float | None:
    if not text:
        return None
    # Bevorzugt Zahlen direkt neben EUR / € extrahieren
    m_eur = re.search(r"(?:€|EUR)\s*([\d\.]+(?:,\d{1,2})?)|([\d\.]+(?:,\d{1,2})?)\s*(?:€|EUR)", text, re.IGNORECASE)
    raw = None
    if m_eur:
        raw = m_eur.group(1) or m_eur.group(2)
    else:
        cleaned = re.sub(r"[^\d,\.]", "", text)
        raw = cleaned or None
    if not raw:
        return None
    if "," in raw and "." in raw:
        raw = raw.replace(".", "").replace(",", ".")
    elif "," in raw:
        raw = raw.replace(",", ".")
    elif raw.count(".") == 1 and len(raw.split(".")[1]) == 3:
        raw = raw.replace(".", "")
    try:
        val = round(float(raw), 2)
        return val if val >= 0 else None
    except ValueError:
        return None


def parse_auction_end_time(text: str | None) -> datetime | None:
    if not text:
        return None
    s = str(text).strip()
    if not s:
        return None

    # 1) ISO-8601 (z. B. "2026-12-22T14:00:00Z" oder "+01:00")
    try:
        iso_candidate = s.replace("Z", "+00:00")
        if "T" in iso_candidate or re.match(r"^\d{4}-\d{2}-\d{2}", iso_candidate):
            dt = datetime.fromisoformat(iso_candidate)
            return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
    except ValueError:
        pass

    # 2) Deutsches Datumsformat "23.12.2026 14:30" (AT/DE Lokalzeit -> naeherungsweise UTC+1)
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

    # 3) Relative Restzeit ("2T 4Std 15Min" oder "45 Min")
    if any(unit in s.lower() for unit in ("tag", "std", "min", "tg")):
        m_rel = REL_TIME_RE.search(s)
        if m_rel and any(m_rel.groups()):
            days = int(m_rel.group(1) or 0)
            hours = int(m_rel.group(2) or 0)
            mins = int(m_rel.group(3) or 0)
            if days or hours or mins:
                return datetime.now(timezone.utc) + timedelta(days=days, hours=hours, minutes=mins)

    return None


def _http_get_resilient(url: str, timeout_sec: float = 18.0) -> tuple[int, str, str]:
    """Nutzt curl_cffi wenn verfuegbar (bessere Akzeptanz bei Auktionsseiten), sonst httpx."""
    try:
        from curl_cffi import requests as cffi_requests

        with cffi_requests.Session(impersonate="chrome", timeout=timeout_sec) as s:
            r = s.get(url, headers={"Accept-Language": "de-AT,de;q=0.9,en;q=0.8"})
            return int(r.status_code), str(r.text), str(r.url)
    except ImportError:
        with httpx.Client(headers=DEFAULT_AUCTION_HEADERS, timeout=timeout_sec, follow_redirects=True) as client:
            r = client.get(url)
            return int(r.status_code), str(r.text), str(r.url)


class BaseAuctionAdapter(BasePlatformAdapter):
    """
    Gemeinsame Basis fuer oesterreichische & DACH Auktions-/Liquidierungsplattformen.
    Unterstuetzt automatische Effektivpreis-Berechnung (Gebot + Aufgeld + USt.),
    Multi-Strategie-Extraktion (JSON-API / __NEXT_DATA__ / JSON-LD / HTML-Karten)
    und kommagetrennte Keywords.
    """

    platform_name: str = "auction"
    base_url: str = ""
    default_buyer_premium_pct: float = 18.0
    default_vat_pct: float = 20.0
    default_shipping_available: bool = False
    default_location: str = "Österreich (Abholung)"
    item_url_keywords: tuple[str, ...] = ("/lot", "/posten", "/position", "/auktion", "/item", "/object", "/los")

    def __init__(self, timeout_sec: float = 18.0, request_delay_range: tuple[float, float] = (0.4, 0.9)):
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
        """
        Mehrstufige Extraktion (funktioniert auch wenn Frontend-CSS-Klassen wechseln):
          1) Plattform-spezifischer Hook `parse_custom`
          2) JSON-LD (<script type='application/ld+json'>)
          3) Eingebettetes JSON (__NEXT_DATA__ / __NUXT__)
          4) Generischer Auktions-Karten-HTML-Parser
        """
        custom = self.parse_custom(body, page_url)
        if custom:
            return custom

        soup = BeautifulSoup(body, "html.parser")

        ld_items = self._parse_json_ld(soup, page_url)
        if ld_items:
            return ld_items

        next_items = self._parse_embedded_json(soup, page_url)
        if next_items:
            return next_items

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

    def _parse_embedded_json(self, soup: BeautifulSoup, page_url: str) -> list[RawListing]:
        script = soup.find("script", id="__NEXT_DATA__")
        if not script or not script.string:
            return []
        try:
            data = json.loads(script.string)
        except json.JSONDecodeError:
            return []

        found_items: list[dict[str, Any]] = []
        self._collect_lot_dicts(data, found_items)
        results: list[RawListing] = []
        seen: set[str] = set()
        for obj in found_items:
            title = str(obj.get("title") or obj.get("name") or obj.get("headline") or "").strip()
            price_raw = (
                obj.get("currentBid")
                or obj.get("current_bid")
                or obj.get("highestBid")
                or obj.get("startingBid")
                or obj.get("price")
            )
            if isinstance(price_raw, dict):
                price_raw = price_raw.get("amount") or price_raw.get("value")
            price = parse_euro_amount(str(price_raw or ""))
            if not title or price is None or price <= 0:
                continue

            raw_url = str(obj.get("url") or obj.get("slug") or obj.get("href") or "").strip()
            ext_id = str(obj.get("id") or obj.get("lotId") or obj.get("lotNumber") or hashlib.sha1((title + raw_url).encode()).hexdigest()[:16])
            if ext_id in seen:
                continue
            seen.add(ext_id)

            full_url = urljoin(page_url, raw_url) if raw_url else page_url
            ends_raw = obj.get("endDate") or obj.get("endsAt") or obj.get("end_time") or obj.get("closingDate")
            img = obj.get("imageUrl") or obj.get("thumbnailUrl") or obj.get("image")
            if isinstance(img, dict):
                img = img.get("url")
            loc = obj.get("location") or obj.get("city") or obj.get("pickupLocation")
            if isinstance(loc, dict):
                loc = loc.get("city") or loc.get("name")
            bids = obj.get("bidCount") or obj.get("bidsCount") or obj.get("bids")
            bid_int = int(bids) if isinstance(bids, int) else None

            results.append(
                self.make_auction_listing(
                    external_id=ext_id,
                    title=title,
                    bid_price=price,
                    url=full_url,
                    location=str(loc) if loc else None,
                    image_url=urljoin(page_url, str(img)) if img else None,
                    ends_at=parse_auction_end_time(str(ends_raw)) if ends_raw else None,
                    bid_count=bid_int,
                )
            )
        return results

    def _collect_lot_dicts(self, node: Any, out: list[dict[str, Any]], depth: int = 0) -> None:
        if depth > 10 or len(out) >= 120:
            return
        if isinstance(node, dict):
            has_title = any(k in node for k in ("title", "name", "headline"))
            has_bid = any(k in node for k in ("currentBid", "current_bid", "highestBid", "startingBid", "lotNumber"))
            if has_title and has_bid:
                out.append(node)
                return
            for v in node.values():
                self._collect_lot_dicts(v, out, depth + 1)
        elif isinstance(node, list):
            for item in node[:120]:
                self._collect_lot_dicts(item, out, depth + 1)

    def _parse_generic_html_cards(self, soup: BeautifulSoup, page_url: str) -> list[RawListing]:
        """
        Generischer Fallback-Parser fuer klassische Server-Rendered Auktionsseiten
        (z. B. Justiz-Auktion, Zoll-Auktion, Dorotheum-Listen, Karner & Dechow).
        """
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
            price = parse_euro_amount(card_text)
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
# 1) AURENA.AT (Groesste Insolvenz- & Liquidierungsplattform in Oesterreich)
# ==============================================================================
class AurenaAdapter(BaseAuctionAdapter):
    platform_name = "aurena"
    base_url = "https://www.aurena.at/suche"
    # Typische Aurena-Nebenkosten: 18% Aufgeld + 20% USt. auf Gebot & Aufgeld (Faktor ~1.416)
    default_buyer_premium_pct = 18.0
    default_vat_pct = 20.0
    default_shipping_available = False
    default_location = "Österreich (Aurena Abholung)"
    item_url_keywords = ("/posten/", "/auktion/", "/lot/")

    def build_search_url(self, profile: "SearchProfile", keyword: str | None) -> str:
        if profile.query_url and profile.query_url.strip():
            return profile.query_url.strip()
        if keyword:
            return f"https://www.aurena.at/suche?{urlencode({'q': keyword})}"
        return "https://www.aurena.at/auktionen"


# ==============================================================================
# 2) KARNER & DECHOW (Oesterreichische Industrie-, IT- & Konkurs-Auktionen)
# ==============================================================================
class KarnerDechowAdapter(BaseAuctionAdapter):
    platform_name = "karner_dechow"
    base_url = "https://www.karner-dechow.at/auktionen"
    default_buyer_premium_pct = 18.0
    default_vat_pct = 20.0
    default_shipping_available = False
    default_location = "Österreich (Karner & Dechow)"
    item_url_keywords = ("/lot/", "/auktion/", "/position/", "/posten/")

    def build_search_url(self, profile: "SearchProfile", keyword: str | None) -> str:
        if profile.query_url and profile.query_url.strip():
            return profile.query_url.strip()
        if keyword:
            return f"https://www.karner-dechow.at/suche?{urlencode({'search': keyword})}"
        return self.base_url


# ==============================================================================
# 3) DOROTHEUM ONLINE-AUKTIONEN (Wien / Oesterreich)
# ==============================================================================
class DorotheumAdapter(BaseAuctionAdapter):
    platform_name = "dorotheum"
    base_url = "https://www.dorotheum.com/de/s/"
    # Dorotheum Online-Aufgeld (typisch ~22% inkl. USt. im Differenzbesteuerungsmodell)
    default_buyer_premium_pct = 22.0
    default_vat_pct = 0.0
    default_shipping_available = True
    default_location = "Wien / Österreich (Dorotheum)"
    item_url_keywords = ("/de/l/", "/en/l/", "/lot/")

    def build_search_url(self, profile: "SearchProfile", keyword: str | None) -> str:
        if profile.query_url and profile.query_url.strip():
            return profile.query_url.strip()
        if keyword:
            return f"https://www.dorotheum.com/de/s/?{urlencode({'q': keyword})}"
        return "https://www.dorotheum.com/de/a/"


# ==============================================================================
# 4) JUSTIZ-AUKTION (Behoerden- & Pfaendungsauktionen — 0% Aufgeld, 0% USt.!)
# ==============================================================================
class JustizAuktionAdapter(BaseAuctionAdapter):
    platform_name = "justiz_auktion"
    base_url = "https://www.justiz-auktion.de/suche"
    # Riesiger Flipping-Vorteil: KEIN Aufgeld und KEINE zusaetzliche USt.!
    default_buyer_premium_pct = 0.0
    default_vat_pct = 0.0
    default_shipping_available = True
    default_location = "Justiz-Auktion (AT/DE)"
    item_url_keywords = ("/auctiondetails", "/auktion", "/details", "id=")

    def build_search_url(self, profile: "SearchProfile", keyword: str | None) -> str:
        if profile.query_url and profile.query_url.strip():
            return profile.query_url.strip()
        if keyword:
            return f"https://www.justiz-auktion.de/suche?{urlencode({'search_term': keyword})}"
        return "https://www.justiz-auktion.de/"


# ==============================================================================
# 5) ZOLL-AUKTION (Behoerden-IT, Laptops, Mini-PCs, Technik — 0% Aufgeld, 0% USt.!)
# ==============================================================================
class ZollAuktionAdapter(BaseAuctionAdapter):
    platform_name = "zoll_auktion"
    base_url = "https://www.zoll-auktion.de/auktion/suche.php"
    default_buyer_premium_pct = 0.0
    default_vat_pct = 0.0
    default_shipping_available = True
    default_location = "Zoll-Auktion (Behörden-IT / Versand)"
    item_url_keywords = ("/produkt/", "/auktion/produkt/", "id=")

    def build_search_url(self, profile: "SearchProfile", keyword: str | None) -> str:
        if profile.query_url and profile.query_url.strip():
            return profile.query_url.strip()
        if keyword:
            return f"https://www.zoll-auktion.de/auktion/suche.php?{urlencode({'suchbegriff': keyword})}"
        return "https://www.zoll-auktion.de/auktion/kategorie/Computer_und_Zubeh%C3%B6r/27"

    def parse_custom(self, body: str, page_url: str) -> list[RawListing]:
        """Spezifischer Parser fuer die klassische Zoll-Auktion Tabellen-/Listenansicht."""
        soup = BeautifulSoup(body, "html.parser")
        results: list[RawListing] = []
        seen: set[str] = set()

        for link in soup.find_all("a", href=re.compile(r"/auktion/produkt/|auktion\.php\?id=")):
            href = link.get("href", "").strip()
            full_url = urljoin(page_url, href)
            if full_url in seen:
                continue

            container = link.find_parent(["tr", "article", "li", "div"])
            if container is None:
                continue

            title = link.get_text(" ", strip=True)
            if len(title) < 5:
                h = container.find(["h2", "h3", "h4", "strong"])
                title = h.get_text(" ", strip=True) if h else ""
            if len(title) < 5:
                continue

            text = container.get_text(" ", strip=True)
            price = parse_euro_amount(text)
            if price is None or price <= 0:
                continue

            seen.add(full_url)
            m_id = re.search(r"(?:/produkt/[^/]+/|id=)(\d+)", full_url)
            ext_id = m_id.group(1) if m_id else hashlib.sha1(full_url.encode()).hexdigest()[:16]
            ends_at = parse_auction_end_time(text)
            m_bids = BIDS_RE.search(text)
            bid_count = int(m_bids.group(1)) if m_bids else None

            img = container.find("img")
            img_url = urljoin(page_url, str(img.get("src"))) if img and img.get("src") else None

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
