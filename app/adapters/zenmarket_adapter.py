from __future__ import annotations

import json
import logging
import os
import random
import re
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, TYPE_CHECKING
from urllib.parse import quote

import httpx

from app.adapters.base import BasePlatformAdapter, RawListing, ScanResult

if TYPE_CHECKING:
    from app.models import SearchProfile

logger = logging.getLogger(__name__)

ZENMARKET_BASE = "https://zenmarket.jp/de"
ZENMARKET_STREAM_URL = f"{ZENMARKET_BASE}/search.aspx?stream=1"
ZENMARKET_WARMUP_URL = f"{ZENMARKET_BASE}/search.aspx?browse=28&q=3DS&sort=DateDesc"
FRANKFURTER_API_URL = "https://api.frankfurter.dev/v1/latest?base=EUR&symbols=JPY"

# ZenMarket Shop-IDs:
# 28 = JDirectItems Auction (Yahoo! Auctions Japan)
# 27 = Mercari Japan
# 68 = JDirectItems Flea (Yahoo! / PayPay Flea Market)
ZENMARKET_STORES: tuple[int, ...] = (28, 27, 68)

SHOP_LABELS: dict[int, str] = {
    28: "Yahoo! Auctions",
    27: "Mercari JP",
    68: "Yahoo Flea",
    25: "Rakuma",
}

SHOP_SHORT_PREFIX: dict[int, str] = {
    28: "ya",
    27: "mc",
    68: "yf",
    25: "rk",
}

JAPAN_PLATFORMS: set[str] = {"zenmarket"}
JAPAN_CATEGORIES: tuple[str, ...] = (
    "japan_consoles",
    "japan_games",
    "japan_tech",
    "japan_club_nintendo",
    "japan_exclusives",
)

# 2026 Oesterreich / EU Import-Parameter fuer ehrliche Landed-Cost-Kalkulation
ZENMARKET_FEE_JPY = 500.0          # Fix 500 JPY pro Artikel (keine %-Aufschlaege)
JP_DOMESTIC_SHIPPING_EUR = 4.50    # Typischer Inlands-Versand in Japan falls nicht gratis
INTL_SHIPPING_SINGLE_EUR = 24.00   # Einzelpaket Luftpost/Kurier JP -> AT
INTL_SHIPPING_BUNDLE5_EUR = 6.00   # Anteilig pro Artikel bei 5er-Sammelpaket (30 € / 5, Konsolidierung gratis)
AT_VAT_RATE = 0.20                 # 20 % Einfuhrumsatzsteuer (EUSt) in Oesterreich
EU_FLAT_DUTY_UNDER_150_EUR = 3.00  # Ab 1. Juli 2026: 3 € EU-Pauschalzoll pro Tarifkategorie (< 150 €)
BUNDLE_SIZE = 5

_FX_CACHE: dict[str, float] = {"rate": 0.0, "fetched_at": 0.0}
_FX_TTL_SECONDS = 6 * 3600

YEN_IN_LOC_RE = re.compile(r"¥\s*([\d,\.]+)")


def get_jpy_per_eur_rate() -> float:
    """
    Holt den aktuellen EZB EUR->JPY Wechselkurs via Frankfurter API (0 €, kein Key)
    und cached ihn fuer 6 Stunden. Fallback: JPY_EUR_FALLBACK_RATE (Standard 173.0).
    """
    now = time.time()
    if _FX_CACHE["rate"] > 50.0 and (now - _FX_CACHE["fetched_at"]) < _FX_TTL_SECONDS:
        return _FX_CACHE["rate"]

    fallback = float(os.getenv("JPY_EUR_FALLBACK_RATE", "173.0") or "173.0")
    try:
        with httpx.Client(timeout=8.0) as client:
            resp = client.get(FRANKFURTER_API_URL)
            if resp.status_code == 200:
                rate = float(resp.json()["rates"]["JPY"])
                if 80.0 <= rate <= 300.0:
                    _FX_CACHE["rate"] = rate
                    _FX_CACHE["fetched_at"] = now
                    logger.info("Live EUR/JPY Wechselkurs geladen: 1 EUR = %.2f JPY", rate)
                    return rate
    except Exception as exc:
        logger.debug("Frankfurter FX-Abruf fehlgeschlagen (%s) - nutze Fallback %.1f", exc, fallback)

    _FX_CACHE["rate"] = fallback
    _FX_CACHE["fetched_at"] = now
    return fallback


@dataclass(frozen=True)
class JapanLandedCost:
    price_jpy: int
    price_eur: float
    jpy_rate: float
    zm_fee_eur: float
    jp_shipping_eur: float
    bundle_total_eur: float      # Real pro Artikel im 5er-Sammelpaket (ZenMarket IOSS / gratis Konsolidierung)
    single_total_eur: float      # Real bei Einzelversand (inkl. vollem Versand + 20% EUSt + 3€ EU-Zoll)
    single_no_ioss_eur: float    # Warnwert inkl. 7,20 € (bzw. 14,40 €) Post-Abfertigung ohne IOSS
    over_150_ioss_limit: bool


def calculate_japan_landed_cost(
    *,
    price_eur: float | None = None,
    price_jpy: int | None = None,
    jpy_rate: float | None = None,
    free_jp_shipping: bool = False,
) -> JapanLandedCost:
    """
    Transparente 2026er Oesterreich-Landed-Cost-Rechnung fuer ZenMarket:
    - ZenMarket-Gebuehr: fix 500 JPY (~2,89 €), 0 % Konsolidierung, 60 Tage gratis Lager.
    - EUSt: 20 % auf (Warenwert + JP-Inland + int. Versand).
    - EU-Zoll ab Juli 2026: 3,00 € Pauschalzoll pro Warenkategorie bis 150 € (im 5er-Paket gleicher
      Kategorie nur 0,60 € anteilig pro Geraet!).
    - Ueber 150 € Warenwert greift kein IOSS -> Post/Kurier verrechnet ~14,40 € Importabfertigung.
    """
    rate = jpy_rate or get_jpy_per_eur_rate()
    if price_jpy is not None and price_jpy > 0:
        jpy_int = int(price_jpy)
        eur_val = round(jpy_int / rate, 2)
    else:
        eur_val = round(max(0.0, float(price_eur or 0.0)), 2)
        jpy_int = int(round(eur_val * rate))

    zm_fee = round(ZENMARKET_FEE_JPY / rate, 2)
    jp_ship = 0.0 if free_jp_shipping else JP_DOMESTIC_SHIPPING_EUR
    over_150 = eur_val > 150.0

    # 1) 5er-Sammelpaket (Konsolidierung gratis bei ZenMarket!)
    bundle_tax_base = eur_val + jp_ship + INTL_SHIPPING_BUNDLE5_EUR
    bundle_vat = bundle_tax_base * AT_VAT_RATE
    bundle_duty = 0.0 if over_150 else (EU_FLAT_DUTY_UNDER_150_EUR / BUNDLE_SIZE)
    bundle_clearance = (14.40 / BUNDLE_SIZE) if over_150 else 0.0
    bundle_total = round(eur_val + zm_fee + jp_ship + INTL_SHIPPING_BUNDLE5_EUR + bundle_vat + bundle_duty + bundle_clearance, 2)

    # 2) Einzelversand (Warnwert, warum 1 einzelnes 25€-Geraet sich selten lohnt!)
    single_tax_base = eur_val + jp_ship + INTL_SHIPPING_SINGLE_EUR
    single_vat = single_tax_base * AT_VAT_RATE
    single_duty = 0.0 if over_150 else EU_FLAT_DUTY_UNDER_150_EUR
    single_ioss_total = round(eur_val + zm_fee + jp_ship + INTL_SHIPPING_SINGLE_EUR + single_vat + single_duty, 2)
    post_fee = 14.40 if over_150 else 7.20
    single_no_ioss = round(single_ioss_total + post_fee, 2)

    return JapanLandedCost(
        price_jpy=jpy_int,
        price_eur=eur_val,
        jpy_rate=rate,
        zm_fee_eur=zm_fee,
        jp_shipping_eur=jp_ship,
        bundle_total_eur=bundle_total,
        single_total_eur=single_ioss_total,
        single_no_ioss_eur=single_no_ioss,
        over_150_ioss_limit=over_150,
    )


def detect_japan_system_and_region(title: str, description: str | None = None) -> dict[str, str]:
    """
    Ordnet ein Japan-Inserat dem exakten System und Region-Lock-Status zu.
    """
    hay = f"{title or ''} {description or ''}".lower()
    if any(k in hay for k in ("クラブニンテンドー", "club nintendo")):
        return {"system": "Club Nintendo", "region": "Sammlerstück", "region_tone": "ok"}
    if any(k in hay for k in ("new 2ds", "newニンテンドー2ds", "new 3ds", "newニンテンドー3ds", "3ds", "2ds")):
        return {"system": "3DS / 2DS", "region": "JP · CFW-fähig", "region_tone": "warn"}
    if any(k in hay for k in ("ps vita", "psvita", "pch-1000", "pch-2000", "pch-1100", "vita")):
        return {"system": "PS Vita", "region": "Region-Free", "region_tone": "ok"}
    if any(k in hay for k in ("gamecube", "ゲームキューブ", "ウェーブバード", "wavebird", "ゲームボーイプレーヤー", "panasonic q", "パナソニックq")):
        return {"system": "GameCube", "region": "JP · Mod/Freeloader", "region_tone": "warn"}
    if any(k in hay for k in ("ゲームボーイミクロ", "gameboy micro", "gba", "ゲームボーイアドバンス", "ゲームボーイ", "gameboy", "game boy")):
        return {"system": "GameBoy / GBA", "region": "Region-Free", "region_tone": "ok"}
    if any(k in hay for k in ("dsi", "ds lite", "dsライト", "ニンテンドーds", "nintendo ds", "nds")):
        is_dsi = "dsi" in hay
        return {
            "system": "DS / DSi",
            "region": "JP · CFW-fähig" if is_dsi else "Region-Free",
            "region_tone": "warn" if is_dsi else "ok",
        }
    return {"system": "Japan Retro", "region": "JP Import", "region_tone": "muted"}


def parse_japan_listing_meta(listing: Any) -> dict[str, Any]:
    """
    Extrahiert strukturierte Japan-Infos fuer Dashboard-Karten & Discord aus Listing-Feldern
    (ohne zusaetzliche DB-Spalten zu benoetigen).
    """
    loc = str(getattr(listing, "location", "") or "")
    desc = str(getattr(listing, "description_short", "") or "")
    title = str(getattr(listing, "title", "") or "")

    # Marketplace erkennen
    if "Yahoo! Auctions" in loc:
        marketplace = "Yahoo! Auctions"
    elif "Mercari" in loc:
        marketplace = "Mercari JP"
    elif "Yahoo Flea" in loc or "Flea" in loc:
        marketplace = "Yahoo Flea"
    else:
        marketplace = "ZenMarket JP"

    # Original-Yen-Preis aus location lesen (z. B. "Mercari JP · ¥26,000")
    jpy_val: int | None = None
    m_yen = YEN_IN_LOC_RE.search(loc)
    if m_yen:
        try:
            jpy_val = int(m_yen.group(1).replace(",", "").replace(".", ""))
        except ValueError:
            jpy_val = None

    free_jp_ship = "Free JP" in loc or "Gratis JP" in loc
    cost = calculate_japan_landed_cost(
        price_eur=float(getattr(listing, "price", 0.0) or 0.0),
        price_jpy=jpy_val,
        free_jp_shipping=free_jp_ship,
    )

    # Deutsche KI-Uebersetzung extrahieren, falls vom AI-Gatekeeper gespeichert
    de_title: str | None = None
    clean_desc = desc
    if desc.startswith("DE: "):
        parts = desc.split(" | ", 1)
        de_title = parts[0][4:].strip()
        clean_desc = parts[1].strip() if len(parts) > 1 else ""

    sys_info = detect_japan_system_and_region(title, desc)

    return {
        "marketplace": marketplace,
        "free_jp_ship": free_jp_ship,
        "cost": cost,
        "de_title": de_title,
        "clean_desc": clean_desc,
        "system": sys_info["system"],
        "region": sys_info["region"],
        "region_tone": sys_info["region_tone"],
        "is_yahoo_auction": marketplace == "Yahoo! Auctions",
    }


def _create_zenmarket_session(timeout_sec: float):
    try:
        from curl_cffi import requests as cffi_requests

        return cffi_requests.Session(impersonate="chrome", timeout=timeout_sec), "curl_cffi"
    except ImportError:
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


def _parse_iso_datetime(raw: str | None) -> datetime | None:
    if not raw or not str(raw).strip():
        return None
    s = str(raw).strip()
    # Python 3.11 mag max. 6 Nachkommastellen bei Sekunden (ZenMarket sendet teils 7: .0000000+09:00)
    s = re.sub(r"\.(\d{6})\d+", r".\1", s)
    if s.endswith("Z"):
        s = s[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(s)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc)
    except ValueError:
        return None


def _build_zenmarket_product_url(shop_int: int, prod_id: str, sku: str, raw_url: str) -> str:
    if shop_int == 28:
        code = prod_id or sku
        return f"{ZENMARKET_BASE}/auction.aspx?itemCode={quote(code)}"
    if shop_int == 27:
        code = sku or prod_id
        return f"{ZENMARKET_BASE}/product.aspx?shop=mercari&itemCode={quote(code)}"
    if shop_int == 68:
        code = sku or prod_id
        return f"{ZENMARKET_BASE}/product.aspx?shop=jdirectitemsflea&itemCode={quote(code)}"
    if shop_int == 25:
        code = sku or prod_id
        return f"{ZENMARKET_BASE}/product.aspx?shop=rakuma&itemCode={quote(code)}"
    if raw_url:
        return f"{ZENMARKET_BASE}/product.aspx?shop=othershop&u={quote(raw_url, safe='')}"
    return f"{ZENMARKET_BASE}/search.aspx"


def parse_zenmarket_sse_response(
    sse_text: str,
    jpy_rate: float,
) -> list[RawListing]:
    """
    Parst den SSE-Stream von `POST /de/search.aspx?stream=1` in saubere RawListings
    inkl. EUR-Umrechnung & AT-Sammelpaket-Effektivpreis.
    """
    results: list[RawListing] = []
    seen_ids: set[str] = set()

    for block in (sse_text or "").split("\n\n"):
        if "data:" not in block:
            continue
        event_type = ""
        data_str = ""
        for line in block.splitlines():
            if line.startswith("event:"):
                event_type = line.split(":", 1)[1].strip()
            elif line.startswith("data:"):
                data_str = line.split(":", 1)[1].strip()
        if event_type != "store-result" or not data_str:
            continue

        try:
            payload = json.loads(data_str)
        except Exception:
            continue

        products = payload.get("products") or []
        for p in products:
            if not isinstance(p, dict):
                continue
            if p.get("isOutOfStock") or p.get("isNotForSale") or p.get("isForAdult"):
                continue

            raw_shop = p.get("shop")
            try:
                shop_int = int(raw_shop)
            except (TypeError, ValueError):
                shop_int = 28

            prod_id = str(p.get("id") or "").strip()
            sku = str(p.get("sku") or prod_id).strip()
            title = str(p.get("title") or "").strip()
            if not title or not (prod_id or sku):
                continue

            try:
                price_jpy = int(round(float(p.get("price") or 0)))
            except (TypeError, ValueError):
                continue
            if price_jpy <= 0:
                continue

            prefix = SHOP_SHORT_PREFIX.get(shop_int, "jp")
            ext_id = f"{prefix}_{sku or prod_id}"
            if ext_id in seen_ids:
                continue
            seen_ids.add(ext_id)

            free_jp = bool(p.get("isFreeShipping"))
            cost = calculate_japan_landed_cost(
                price_jpy=price_jpy,
                jpy_rate=jpy_rate,
                free_jp_shipping=free_jp,
            )

            add_data = p.get("additionalData") or {}
            ends_at = _parse_iso_datetime(add_data.get("EndTime")) if isinstance(add_data, dict) else None
            bid_count: int | None = None
            buyout_jpy: int | None = None
            if isinstance(add_data, dict):
                if add_data.get("Bids") is not None:
                    try:
                        bid_count = int(add_data["Bids"])
                    except (TypeError, ValueError):
                        bid_count = None
                if add_data.get("BuyoutPrice") is not None:
                    try:
                        buyout_jpy = int(float(add_data["BuyoutPrice"]))
                    except (TypeError, ValueError):
                        buyout_jpy = None

            images = p.get("images") or []
            image_url = str(images[0]).strip() if (isinstance(images, list) and images) else None

            cond_label: str | None = None
            conds = p.get("conditions") or []
            if isinstance(conds, list) and conds and isinstance(conds[0], dict):
                cond_label = str(conds[0].get("details") or "").strip() or None
            if not cond_label:
                cond_label = "Gebraucht (JP)" if p.get("isUsed") else "Neu (JP)"

            shop_label = SHOP_LABELS.get(shop_int, "ZenMarket JP")
            loc_parts = [shop_label, f"¥{price_jpy:,}"]
            if free_jp:
                loc_parts.append("Free JP")
            location_str = " · ".join(loc_parts)

            desc_bits: list[str] = []
            raw_desc = str(p.get("description") or "").strip()
            if raw_desc:
                desc_bits.append(raw_desc[:350])
            if buyout_jpy and buyout_jpy > price_jpy:
                desc_bits.append(f"Sofortkauf: ¥{buyout_jpy:,} (≈ {round(buyout_jpy / jpy_rate, 0):.0f} €)")
            if cond_label:
                desc_bits.append(f"Zustand: {cond_label}")
            description_short = " | ".join(desc_bits)[:900] or None

            zm_url = _build_zenmarket_product_url(shop_int, prod_id, sku, str(p.get("url") or ""))

            # Hinweis: is_auction=False verhindert Vermischung mit dem AT-/DE-Liquidierungs-Tab /auctions
            # und sorgt fuer sofortige Alerts bei neuen Japan-Funden; ends_at & bid_count bleiben voll erhalten!
            results.append(
                RawListing(
                    platform="zenmarket",
                    external_id=ext_id,
                    title=title[:300],
                    price=cost.price_eur,
                    currency="EUR",
                    description_short=description_short,
                    location=location_str[:160],
                    condition=cond_label[:120] if cond_label else None,
                    shipping_available=True,
                    url=zm_url,
                    image_url=image_url,
                    country_code="JP",
                    is_foreign=False,
                    is_auction=False,
                    ends_at=ends_at,
                    bid_count=bid_count,
                    buyer_premium_pct=0.0,
                    vat_pct=20.0,
                    effective_price=cost.bundle_total_eur,
                )
            )

    return results


class ZenMarketAdapter(BasePlatformAdapter):
    """
    Durchsucht gleichzeitig Yahoo! Auctions Japan (28), Mercari Japan (27) und Yahoo! Flea Market (68)
    ueber ZenMarkets offiziellen serverseitigen SSE-Stream (`POST /de/search.aspx?stream=1`).
    - Umgeht den EWR-Geo-Block von Yahoo! Auctions komplett.
    - Alle Links fuehren direkt auf ZenMarket (DE) mit transparenten 500-¥-Fixgebuehren.
    - Rechnet jeden Treffer live per EZB-Kurs in EUR + ehrlichen AT-Sammelpaket-Endpreis um.
    """

    platform_name = "zenmarket"

    def __init__(
        self,
        timeout_sec: float = 25.0,
        page_size: int = 20,
        max_keywords_per_run: int = 4,
        request_delay_range: tuple[float, float] = (0.7, 1.4),
    ):
        self.timeout_sec = timeout_sec
        self.page_size = page_size
        self.max_keywords_per_run = max_keywords_per_run
        self.request_delay_range = request_delay_range

    @staticmethod
    def split_keywords(raw_keywords: str | None) -> list[str]:
        if not raw_keywords:
            return []
        out: list[str] = []
        seen: set[str] = set()
        for kw in raw_keywords.split(","):
            s = kw.strip()
            if s and s.lower() not in seen:
                seen.add(s.lower())
                out.append(s)
        return out

    def fetch_listings(
        self,
        profile: "SearchProfile",
        *,
        is_baseline: bool = False,
        scan_tick: int = 0,
    ) -> ScanResult:
        kw_list = self.split_keywords(profile.keywords)
        if not kw_list:
            return ScanResult(listings=[], is_complete=False, status="ok")

        if len(kw_list) > self.max_keywords_per_run and not is_baseline:
            offset = (scan_tick * self.max_keywords_per_run) % len(kw_list)
            rotated = kw_list[offset:] + kw_list[:offset]
            keywords = rotated[: self.max_keywords_per_run]
        else:
            keywords = kw_list[: self.max_keywords_per_run]

        jpy_rate = get_jpy_per_eur_rate()
        min_jpy = int(round(profile.min_price * jpy_rate)) if profile.min_price else None
        max_jpy = int(round(profile.max_price * jpy_rate)) if profile.max_price else None

        session, engine = _create_zenmarket_session(self.timeout_sec)
        collected: list[RawListing] = []
        seen_ids: set[str] = set()

        try:
            # Session-Cookie ueber normale Suchseite abholen
            try:
                session.get(ZENMARKET_WARMUP_URL, timeout=self.timeout_sec)
            except Exception as exc:
                logger.debug("ZenMarket Warmup Hinweis: %s", exc)

            headers = {
                "Content-Type": "application/json",
                "Accept": "text/event-stream, application/json, */*",
                "Origin": "https://zenmarket.jp",
                "Referer": ZENMARKET_WARMUP_URL,
            }

            for idx, kw in enumerate(keywords):
                if idx > 0:
                    time.sleep(random.uniform(*self.request_delay_range))

                body = {
                    "stores": list(ZENMARKET_STORES),
                    "query": kw,
                    "page": 1,
                    "pageSize": self.page_size,
                    "minPrice": min_jpy,
                    "maxPrice": max_jpy,
                    "conditions": None,
                    "sellerType": None,
                    "sortOption": 8,  # Neueste zuerst
                    "skipQueryProcessing": False,
                    "showAdultGoods": False,
                    "storeFilters": {},
                    "collection": None,
                    "recommendedCategory": None,
                    "unifiedCategoryId": None,
                    "unifiedElementIds": [],
                    "conditionSearchType": 0,
                    "conditionSearchNewType": 0,
                    "conditionSearchUsedTypes": [],
                }

                resp = session.post(
                    ZENMARKET_STREAM_URL,
                    headers=headers,
                    json=body,
                    timeout=self.timeout_sec,
                )
                sc = int(getattr(resp, "status_code", 0))
                if sc in (403, 429):
                    return ScanResult(
                        listings=collected,
                        is_complete=False,
                        status="blocked",
                        error_message=f"ZenMarket HTTP {sc} ({engine}) bei Keyword={kw!r}",
                    )
                if sc != 200:
                    logger.warning("ZenMarket HTTP %s bei Keyword=%r", sc, kw)
                    continue

                parsed_items = parse_zenmarket_sse_response(str(resp.text or ""), jpy_rate)
                for it in parsed_items:
                    if it.external_id not in seen_ids:
                        seen_ids.add(it.external_id)
                        collected.append(it)

            return ScanResult(listings=collected, is_complete=False, status="ok")

        except Exception as exc:
            logger.warning("ZenMarket-Fehler fuer Profil #%s (%s): %s", profile.id, engine, exc)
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
