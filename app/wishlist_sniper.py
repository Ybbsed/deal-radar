from __future__ import annotations

import json
import logging
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from app.filters import detect_listing_language

logger = logging.getLogger(__name__)

WISHLIST_PATH = Path(__file__).resolve().parent / "wishlist.json"
_CACHE: dict[str, Any] = {"mtime": 0.0, "data": None}

UHD_4K_RE = re.compile(r"\b(4k|uhd|ultra\s*hd|2160p)\b", re.IGNORECASE)
NOT_4K_RE = re.compile(r"\b(kein\w*\s+4k|nicht\s+4k|ohne\s+4k|kein\w*\s+uhd)\b", re.IGNORECASE)
BLURAY_RE = re.compile(r"\b(blu[\s\-]?ray\w*|bd\b|steelbook\w*|4k|uhd)\b", re.IGNORECASE)
DVD_ONLY_RE = re.compile(r"\bdvd\w*\b", re.IGNORECASE)
COMPLETE_BOX_RE = re.compile(
    r"\b("
    r"komplett\w*|gesamt\w*|complete|box|trilogie|trilogy|doppelbox|bundle|collection|"
    r"alle\s+staffeln|alle\s+filme|alle\s+3|alle\s+teile|sammlung|paket|"
    r"staffel\s*1\s*[-–bis]+\s*[3-9]|staffel\s*1\s*[-–bis]+\s*1[01]|"
    r"s1\s*[-–]+\s*s?[3-9]|s1\s*[-–]+\s*s?1[01]|"
    r"1\s*[-–&+]+\s*2|1\s*[-–]+\s*3|1\s*[-–]+\s*4|1\s*[-–]+\s*6|1\s*[-–]+\s*8|1\s*[-–]+\s*9|1\s*[-–]+\s*11|"
    r"part\s*(?:1|one)\s*(?:&|und|\+)\s*(?:2|two)|kapitel\s*1\s*(?:&|und|\+)\s*2"
    r")\b",
    re.IGNORECASE,
)
BUNDLE_MULTI_RE = re.compile(
    r"\b(paket|sammlung|konvolut|set|alle\s*[34]|4\s*teile|3\s*teile|teil\s*1\s*[-–]+\s*4)\b",
    re.IGNORECASE,
)
SINGLE_SEASON_ONLY_RE = re.compile(
    r"\b(staffel\s*[1-9]\b(?!\s*[-–bis+/,&])|season\s*[1-9]\b(?!\s*[-–to+/,&])|einzelstaffel|nur\s+staffel)\b",
    re.IGNORECASE,
)
FOREIGN_IMPORT_RE = re.compile(
    r"\b(ohne\s+de\w*\s*ton|kein\s+deutsch|no\s+german|englisch\s+only|english\s+only|französisch|italienisch|spanisch|vf\b|vff\b)\b",
    re.IGNORECASE,
)
LOCKPREIS_TEXT_RE = re.compile(
    r"\b(ab\s*1\s*€|ab\s*2\s*€|pro\s*stück|pro\s*stueck|je\s*stück|je\s*stueck|preis\s*pro|preisliste|einzelverkauf|auf\s*anfrage|vb\s*1\s*€)\b",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class WishlistMatch:
    item_id: str
    item_title: str
    group: str
    limit_eur: float
    matched_format: str
    market_ref: str
    criteria: str
    price_eur: float

    @property
    def under_limit_pct(self) -> int:
        if self.limit_eur <= 0:
            return 0
        return max(0, int(round(((self.limit_eur - self.price_eur) / self.limit_eur) * 100.0)))


def load_wishlist_config() -> dict[str, Any]:
    if not WISHLIST_PATH.is_file():
        return {"global_excludes": [], "bootleg_blocklist": [], "items": []}
    mtime = WISHLIST_PATH.stat().st_mtime
    if _CACHE["data"] is not None and _CACHE["mtime"] == mtime:
        return _CACHE["data"]
    data = json.loads(WISHLIST_PATH.read_text(encoding="utf-8"))
    _CACHE["mtime"] = mtime
    _CACHE["data"] = data
    return data


def _contains_term(haystack_low: str, term: str) -> bool:
    t = (term or "").strip().lower()
    if not t:
        return False
    if len(t) <= 5 and t.replace(" ", "").isalnum():
        return bool(re.search(rf"\b{re.escape(t)}\b", haystack_low))
    return t in haystack_low


def match_wishlist_listing(
    *,
    title: str,
    description_short: str | None = None,
    price: float,
    platform: str = "",
    location: str | None = None,
) -> WishlistMatch | None:
    """
    Prueft blitzschnell, ob ein Inserat ein BRUTALES Schnaeppchen von deiner
    Sofort-Kaufen Wishlist ist (strikter Preis- & Format-Check vor Gemini).
    """
    if price is None or price <= 0:
        return None
    if (platform or "").lower() == "zenmarket":
        return None

    cfg = load_wishlist_config()
    title_low = (title or "").lower()
    desc_low = (description_short or "").lower()
    hay_low = f"{title_low} {desc_low}"

    # 1) Fremdsprachige Vinted-Inserate (FR/IT/ES/NL/PL) sofort blocken
    if (platform or "").lower() != "willhaben":
        lang = detect_listing_language(title, description_short)
        if lang in ("fr", "it", "es", "nl", "pl"):
            return None
    if FOREIGN_IMPORT_RE.search(hay_low):
        return None

    # 2) Globale Fallen, Bootlegs & Lockpreise sofort raus
    if LOCKPREIS_TEXT_RE.search(hay_low):
        return None
    for b in cfg.get("bootleg_blocklist") or []:
        if _contains_term(hay_low, b):
            return None
    for gex in cfg.get("global_excludes") or []:
        if _contains_term(hay_low, gex):
            return None

    is_4k = bool(UHD_4K_RE.search(hay_low)) and not bool(NOT_4K_RE.search(hay_low))
    has_bluray = bool(BLURAY_RE.search(hay_low))
    has_dvd = bool(DVD_ONLY_RE.search(hay_low)) and not has_bluray
    has_complete = bool(COMPLETE_BOX_RE.search(hay_low))
    is_single_season = bool(SINGLE_SEASON_ONLY_RE.search(title_low)) and not has_complete

    best_match: WishlistMatch | None = None

    for item in cfg.get("items") or []:
        phrases = item.get("match_phrases") or []
        if not any(_contains_term(title_low, p) for p in phrases):
            continue

        if any(_contains_term(hay_low, ex) for ex in (item.get("exclude_any") or [])):
            continue

        fmt_mode = str(item.get("format_mode") or "")
        req_box = bool(item.get("require_complete_box", False))
        limit_eur = float(item.get("max_price") or 0.0)
        matched_format = "Standard"

        if fmt_mode == "4k_only":
            if not is_4k or has_dvd:
                continue
            limit_eur = float(item.get("max_price_4k") or limit_eur)
            matched_format = "4K UHD"

        elif fmt_mode == "bluray_or_4k":
            if has_dvd:
                continue
            if not (has_bluray or is_4k):
                continue
            if req_box and (not has_complete or is_single_season):
                continue
            if is_4k and item.get("max_price_4k"):
                limit_eur = float(item["max_price_4k"])
                matched_format = "4K UHD"
            else:
                matched_format = "Blu-ray"

        elif fmt_mode == "dvd_box":
            if req_box and (not has_complete or is_single_season):
                continue
            matched_format = "DVD Komplettbox"

        elif fmt_mode == "game_cib":
            plat_tokens = item.get("platform_tokens") or []
            if plat_tokens and not any(_contains_term(hay_low, pt) for pt in plat_tokens):
                continue
            if item.get("max_price_bundle") and BUNDLE_MULTI_RE.search(hay_low):
                limit_eur = float(item["max_price_bundle"])
                matched_format = "CIB Paket"
            else:
                matched_format = "PAL CIB"

        # 1€-Lockpreis-Schutz bei teureren Grails
        if limit_eur >= 20.0 and price < 2.50:
            continue
        if limit_eur >= 10.0 and price <= 1.0:
            continue

        if price <= limit_eur:
            cand = WishlistMatch(
                item_id=str(item["id"]),
                item_title=str(item["title"]),
                group=str(item.get("group") or "wishlist"),
                limit_eur=limit_eur,
                matched_format=matched_format,
                market_ref=str(item.get("market_ref") or ""),
                criteria=str(item.get("criteria") or ""),
                price_eur=float(price),
            )
            if best_match is None or cand.under_limit_pct > best_match.under_limit_pct:
                best_match = cand

    return best_match
