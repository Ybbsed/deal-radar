from __future__ import annotations

import re

# Globale Ausschluss-Regeln fuer ALLE Profile (Wortgrenzen-sicher):
# 1) Tausch-Angebote (ohne "kein Umtausch" / "Austausch" zu blockieren)
# 2) Briefmarken, Schwarzdrucke & Sammlermuenzen
# 3) Gewerbliche Reparatur-/Service-/Ankauf-Werbeanzeigen (z. B. Express Handyreparaturen)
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
