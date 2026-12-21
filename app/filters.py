from __future__ import annotations

import json
import re
from functools import lru_cache
from pathlib import Path

WHITELIST_PATH = Path(__file__).resolve().parent / "book_whitelist.json"

# Globale Ausschluss-Regeln fuer ALLE Profile (Wortgrenzen-sicher):
# 1) Tausch-Angebote (ohne "kein Umtausch" / "Austausch" zu blockieren)
# 2) Briefmarken, Schwarzdrucke & Sammlermuenzen
# 3) Gewerbliche Reparatur-/Service-/Ankauf-Werbeanzeigen
# 4) Schallplatten / Vinyl / Langspielplatten / Musikkassetten
GLOBAL_EXCLUDE_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(
        r"(?<!um)(?<!aus)(?<!ein)\b("
        r"tausch|tausche|tauschen|tauscht|tauschgeschäft|tauschgeschaeft|"
        r"tauschbörse|tauschboerse|tauschwert|auchtausch\w*|tauschangebot\w*"
        r")\b",
        re.IGNORECASE,
    ),
    re.compile(
        r"\b("
        r"briefmarke\w*|schwarzdruck\w*|ersttagsbrief\w*|postfrisch|"
        r"sondermünze\w*|sondermuenze\w*|gedenkmünze\w*|gedenkmuenze\w*|"
        r"münzsammlung\w*|muenzsammlung\w*|numismatik"
        r")\b",
        re.IGNORECASE,
    ),
    re.compile(
        r"\b("
        r"handyreparatur\w*|smartphone\s*reparatur\w*|reparaturservice\w*|"
        r"reparaturen|reparieren|express\s+reparatur\w*|"
        r"displaytausch|displaywechsel|akkutausch|akkuwechsel|"
        r"handywerkstatt|dienstleistung\w*|wir\s+kaufen"
        r")\b",
        re.IGNORECASE,
    ),
    re.compile(
        r"\b("
        r"schallplatte\w*|vinyl\w*|langspielplatte\w*|doppel-?lp|"
        r"musikkassette\w*|tonband\w*|audiokassette\w*|musik-?cd\w*"
        r")\b",
        re.IGNORECASE,
    ),
)

POKEMON_RE = re.compile(
    r"\b("
    r"pokemon\w*|pokémon\w*|pokemn|pokemo|pockemon|pikachu|glurak|glumanda|"
    r"bisasam|schiggy|evoli|mewtu|gengar|pokeball|pokéball|heartgold|soulsilver"
    r")\b",
    re.IGNORECASE,
)

POKEMON_TECH_PATTERN = re.compile(
    r"\b("
    r"spiel|spiele|videospiel|videospiele|game|games|"
    r"switch|nintendo|gameboy|game boy|gba|gbc|nds|3ds|2ds|ds lite|dsi|"
    r"konsole|konsolen|handheld|modul|cartridge|edition|"
    r"smaragd|platin|heartgold|soulsilver|karmesin|purpur|arceus|"
    r"schwert|schild|diamant|perl|rubin|saphir|feuerrot|blattgrün|blattgruen|"
    r"kristall|colosseum|stadium|lets go|let's go|"
    r"go plus|pokeball plus|pokéball plus|"
    r"controller|headset|kopfhörer|kopfhoerer|powerbank|ladestation|"
    r"ladegerät|ladegeraet|wecker|smartwatch|kamera|lautsprecher|tastatur|usb"
    r")\b",
    re.IGNORECASE,
)

# Gaming-Relevanz-Anker: verhindert, dass fachfremder Beifang (z. B. LP/Vinyl, Buecher, Moebel)
# im Gaming-Channel landet.
GAMING_RE = re.compile(
    r"\b("
    r"nintendo|playstation|playstaton|ps2|ps3|ps4|ps5|psp|ps\s*vita|vita|"
    r"xbox|gamecube|game\s*cube|gameboy|game\s*boy|gamboy|gba|gbc|"
    r"nds|3ds|2ds|ds\s*lite|dsi|wii|wii\s*u|switch|swich|"
    r"zelda|mario|luigi|kirby|donkey\s*kong|metroid|fire\s*emblem|pokemon|pokémon|"
    r"animal\s*crossing|splatoon|smash\s*bros|final\s*fantasy|resident\s*evil|"
    r"metal\s*gear|silent\s*hill|god\s*of\s*war|halo|forza|gta|"
    r"konsole\w*|handheld\w*|controller\w*|dualshock|joy[\s\-]?con|"
    r"videospiel\w*|computerspiel\w*|konsolenspiel\w*|gaming|"
    r"spiele\s*(sammlung|konvolut|paket|bundle|set)|spielesammlung|spielekonvolut|spielepaket"
    r")\b",
    re.IGNORECASE,
)

STEPHEN_KING_RE = re.compile(r"\b(stephen\s+king|steven\s+king|stefen\s+king|richard\s+bachman|king)\b", re.IGNORECASE)
MANGA_RE = re.compile(
    r"\b(manga\w*|one\s*piece|berserk|naruto|bleach|dragon\s*ball|akira|vagabond|"
    r"vinland|chainsaw|attack\s+on\s+titan|death\s+note|fullmetal|jujutsu|demon\s+slayer|"
    r"hunter\s*x\s*hunter|jojo|gantz|punpun|junji\s+ito|manhwa|light\s+novel)\b",
    re.IGNORECASE,
)
BLURAY_RE = re.compile(r"\b(blu[\s\-]?ray\w*|steelbook\w*|4k\s*uhd|uhd)\b", re.IGNORECASE)
HOMESERVER_RE = re.compile(
    r"\b(optiplex|thinkcentre|elitedesk|prodesk|nuc|esprimo|mini[\s\-]?pc|n100|n95|n97|"
    r"synology|qnap|nas|homeserver|home\s*server|proxmox|micro\s*pc|tiny\s*pc)\b",
    re.IGNORECASE,
)
PC_UPGRADE_RE = re.compile(
    r"\b(rtx\s*40(70|80|90)|rtx\s*50(70|80|90)|rx\s*7900|rx\s*9070|"
    r"7800x3d|9800x3d|7900x3d|7950x3d|9950x|13700k|14700k|13900k|14900k|"
    r"am5|b650|x670|x870|b850|2\s*tb|4\s*tb|2tb|4tb)\b",
    re.IGNORECASE,
)


@lru_cache(maxsize=1)
def load_book_whitelist() -> tuple[tuple[str, ...], tuple[str, ...]]:
    if not WHITELIST_PATH.is_file():
        return (), ()
    try:
        data = json.loads(WHITELIST_PATH.read_text(encoding="utf-8"))
        authors = tuple(str(a).strip().lower() for a in (data.get("authors") or []) if str(a).strip())
        titles = tuple(str(t).strip().lower() for t in (data.get("titles") or []) if str(t).strip())
        return authors, titles
    except Exception:
        return (), ()


def matches_book_whitelist(title: str, description_short: str | None = None) -> bool:
    authors, titles = load_book_whitelist()
    if not authors and not titles:
        return True
    haystack = f"{title} {description_short or ''}".lower()
    for term in authors + titles:
        if len(term) <= 4:
            if re.search(rf"\b{re.escape(term)}\b", haystack):
                return True
        elif term in haystack:
            return True
    return False


def matches_profile_relevance(
    profile_name: str,
    category: str,
    title: str,
    description_short: str | None = None,
) -> bool:
    pname = (profile_name or "").lower()
    cat = (category or "").lower()
    haystack = f"{title} {description_short or ''}"

    if cat == "pokemon_tech":
        return bool(POKEMON_RE.search(haystack)) and bool(POKEMON_TECH_PATTERN.search(haystack))
    if cat == "pokemon":
        return bool(POKEMON_RE.search(haystack))
    if cat == "gaming":
        return bool(GAMING_RE.search(haystack))
    if "stephen king" in pname:
        return bool(STEPHEN_KING_RE.search(haystack))
    if "manga" in pname:
        return bool(MANGA_RE.search(haystack))
    if cat == "books" or "bestseller" in pname or "goodreads" in pname:
        return matches_book_whitelist(title, description_short)
    if cat == "bluray":
        return bool(BLURAY_RE.search(haystack))
    if cat == "homeserver":
        return bool(HOMESERVER_RE.search(haystack))
    if cat == "tech" or "pc-upgrade" in pname or "hardware" in pname:
        return bool(PC_UPGRADE_RE.search(haystack))

    return True


def normalize_exclude_keywords(raw_excludes: list[str] | str | None) -> list[str]:
    if not raw_excludes:
        return []
    if isinstance(raw_excludes, str):
        return [x.strip().lower() for x in raw_excludes.split(",") if x.strip()]
    return [str(x).strip().lower() for x in raw_excludes if str(x).strip()]


def matches_global_exclude(title: str, description_short: str | None = None) -> bool:
    haystack = f"{title} {description_short or ''}"
    return any(pattern.search(haystack) for pattern in GLOBAL_EXCLUDE_PATTERNS)


def matches_profile_excludes(
    title: str,
    description_short: str | None,
    raw_excludes: list[str] | str | None,
) -> bool:
    if matches_global_exclude(title, description_short):
        return True
    excludes = normalize_exclude_keywords(raw_excludes)
    if not excludes:
        return False
    haystack = f"{title} {description_short or ''}".lower()
    for kw in excludes:
        if (len(kw) <= 3 and kw.isalpha()) or kw.isdigit():
            if re.search(rf"\b{re.escape(kw)}\b", haystack):
                return True
        else:
            if kw in haystack:
                return True
    return False


def is_pokemon_tech_listing(title: str, description_short: str | None = None) -> bool:
    haystack = f"{title} {description_short or ''}"
    return bool(POKEMON_TECH_PATTERN.search(haystack))
