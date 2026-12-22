from __future__ import annotations

import json
import re
from functools import lru_cache
from pathlib import Path

WHITELIST_PATH = Path(__file__).resolve().parent / "book_whitelist.json"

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
    r"spiele\s*(sammlung|konvolut|paket|bundle|set)|spielesammlung|spielekonvolut|spielepaket|"
    r"jeu|jeux|manette|gioco|giochi|juego|juegos"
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

# ==============================================================================
# Japan (ZenMarket: Yahoo! Auctions, Mercari & Flea) Fallen- & Fokus-Filter
# ==============================================================================
JAPAN_JUNK_RE = re.compile(
    r"(ジャンク|部品取り|パーツ取り|動作未確認|通電不可|通電未確認|起動不可|不動品|故障|"
    r"液晶割れ|画面割れ|ヒンジ割れ|破損|訳あり|訳アリ|難あり|難アリ|"
    r"箱のみ|空箱|空き箱|外箱のみ|内箱のみ|説明書のみ|ケースのみ|ソフトのみなし|"
    r"修理代行|修理依頼|リペア|"
    r"リチウム電池|大容量.*バッテリー|交換用バッテリー|互換バッテリー|"
    r"保護フィルム|ガラスフィルム|液晶フィルム|スキンシール|デコシール|"
    r"シリコンカバー|クリアカバー|ハードカバー|保護カバー|アルミケース|"
    r"タッチペンのみ|充電ケーブルのみ|変換アダプタ|互換品|社外品|非純正)",
    re.IGNORECASE,
)

# Nicht gesuchte Konsolen fuer japan_consoles & japan_exclusives (Fokus: Nintendo Handhelds vor Switch + GameCube + PS Vita)
JAPAN_UNWANTED_CONSOLE_RE = re.compile(
    r"(nintendo\s*switch|ニンテンドースイッチ|スイッチライト|switch\s*lite|switch\s*oled|スイッチ有機|"
    r"ps5|ps4|ps3|ps2|ps1|playstation\s*[1-5]|プレイステーション[1-5]|プレステ[1-5]|"
    r"xbox|エックスボックス|wii\s*u|ニンテンドーwii|ファミコン|スーパーファミコン|nintendo\s*64|ニンテンドー64|"
    r"セガサターン|ドリームキャスト|メガドライブ|pcエンジン)",
    re.IGNORECASE,
)

JAPAN_TARGET_HARDWARE_RE = re.compile(
    r"(3ds|2ds|ニンテンドーds|nintendo\s*ds|ds\s*lite|dsライト|dsi|"
    r"ゲームボーイ|game\s*boy|gameboy|gba|gbc|ゲームボーイミクロ|ミクロ|"
    r"ゲームキューブ|game\s*cube|gamecube|パナソニックq|panasonic\s*q|"
    r"ps\s*vita|psvita|pch-?1000|pch-?2000|pch-?1100|ヴィータ|ビータ)",
    re.IGNORECASE,
)

JAPAN_CLUB_NINTENDO_RE = re.compile(
    r"(クラブニンテンドー|club\s*nintendo|クラニン)",
    re.IGNORECASE,
)

JAPAN_EXCLUSIVE_MARKER_RE = re.compile(
    r"(限定|特別仕様|ポケモンセンター|pokemon\s*center|ハイリア|ゼルダ|ムジュラ|"
    r"ピカチュウ|イーブイ|リザードン|モンスターハンター|ファイアーエムブレム|"
    r"ペルソナ|ドラゴンクエスト|どうぶつの森|スマブラ|メトロイド|カービィ|マリオ|"
    r"オレンジ|スパイス|シンフォニック|テイルズ|阪神|ガンダム|シャア|パナソニックq|panasonic\s*q|"
    r"ファミコンカラー|20周年|25周年|30周年|メタリック|極美品|未開封|完品|クラブニンテンドー)",
    re.IGNORECASE,
)

JAPAN_TECH_MARKER_RE = re.compile(
    r"(コントローラー|controller|ウェーブバード|wavebird|ゲームボーイプレーヤー|スタートアップディスク|"
    r"メモリーカード|クレードル|充電台|拡張スライドパッド|アダプタ|周辺機器|d端子|ケーブル|純正)",
    re.IGNORECASE,
)

# ==============================================================================
# Sprach- & Herkunfts-Erkennung fuer Vinted (AT vs. FR / IT / ES / NL / PL)
# ==============================================================================
FRENCH_RE = re.compile(
    r"\b("
    r"carte|cartes|jeu|jeux|boîte|boite|boitier|boîtier|neuf|neuve|état|etat|très|tres|"
    r"avec|sans|pour|lot\s+de|lot|complet|complète|notice|livret|français|francais|française|francaise|"
    r"manette|manettes|câble|cable|chargeur|coffret|tome|tomes|intégrale|integrale|"
    r"vend|vends|jamais|occasion|d'occasion|blister|dorée|dorées|argenté|argentée|"
    r"noir|noire|bleu|bleue|rouge|blanc|blanche|gris|grise|vert|verte|édition|limitée|"
    r"officiel|officielle|fonctionne|cartouche|livre|livres|roman|romans|poche|saison|"
    r"vf|vff|vostfr|léviator|dracaufeu|tortank|florizarre|évoli|rondoudou|salamèche|"
    r"carapuce|bulbizarre|émeraude|platine|écarlate|épée|bouclier|légendes|coeur\s+d'or|"
    r"ame\s+d'argent|âme\s+d'argent|gradée|scellé|scellée|très\s+bon|bon\s+état|comme\s+neuf|"
    r"étui|pochette|housse|stylet|sans\s+boîte|en\s+loose"
    r")\b",
    re.IGNORECASE,
)

ITALIAN_RE = re.compile(
    r"\b("
    r"lotto|gioco|giochi|nuovo|nuova|usato|usata|scatola|manuale|custodia|completo|completa|"
    r"originale|funzionante|vendo|vendesi|ottimo|ottime|ottima|condizioni|stato|senza|"
    r"italiano|italiana|edizione|limitata|caricabatterie|caricatore|cavo|sigillato|sigillata|"
    r"perfetto|perfetta|dorate|dorata|libri|libro|fumetti|fumetto|volume|volumi|collezione|"
    r"stagione|cofanetto|pellicola|nero|bianco|rosso|blu|verde|giallo|grigio|cartuccia|"
    r"smeraldo|platino|zaffiro|rubino|spada|scudo|scarlatto|violetto|leggende|bustina|gradata|"
    r"come\s+nuovo|buone\s+condizioni"
    r")\b",
    re.IGNORECASE,
)

SPANISH_RE = re.compile(
    r"\b("
    r"juego|juegos|nuevo|nueva|usado|usada|caja|español|espanol|mando|precintado|precintada|"
    r"lote|tomo|tomos|película|pelicula|cargador|buen\s+estado|como\s+nuevo|sin\s+abrir|"
    r"edición|limitada|cartucho|consola"
    r")\b",
    re.IGNORECASE,
)

DUTCH_RE = re.compile(
    r"\b("
    r"nieuw|gebruikt|doos|spel|spellen|nederlands|goede\s+staat|zonder|met\s+doos|"
    r"boek|boeken|oplader|zwart|wit|rood|blauw|groen|geel|grijs|compleet|werkend"
    r")\b",
    re.IGNORECASE,
)

POLISH_RE = re.compile(
    r"\b("
    r"używany|uzywany|pudełko|pudelko|zestaw|gra|gry|polski|książka|ksiazka|stan\s+bardzo\s+dobry|"
    r"ładowarka|ladowarka|konsola|nowy|nowa|komplet"
    r")\b",
    re.IGNORECASE,
)

GERMAN_RE = re.compile(
    r"[äöüßÄÖÜ]|\b("
    r"spiel|spiele|konsole|konsolen|gebraucht|zustand|neuwertig|hülle|huelle|anleitung|ovp|"
    r"verpackung|ladekabel|ladegerät|ladegeraet|deutsch|deutsche|deutsches|österreich|oesterreich|"
    r"wien|graz|linz|salzburg|innsbruck|klagenfurt|st\.\s*pölten|bregenz|eisenstadt|"
    r"sammlung|konvolut|paket|bücher|buecher|buch|band|bände|baende|komplett|funktioniert|"
    r"einwandfrei|ohne|mit|und|oder|für|fuer|stück|stueck|neu|versand|abholung|inkl|inklusive|"
    r"tasche|zubehör|zubehoer|schwarz|weiß|weiss|rot|blau|grün|gruen|gelb|grau|silber|"
    r"smaragd|platin|feuerrot|blattgrün|kristall|karmesin|purpur|schwert|schild|rubin|saphir|"
    r"sonne|mond|staffel|sehr\s+gut|gut\s+erhalten|wie\s+neu|kaum|wenig|selten|stift|"
    r"speicherkarte|modul|module|originalverpackung|kabel|netzteil|getestet|top\s+zustand"
    r")\b",
    re.IGNORECASE,
)

AUSTRIAN_CITY_RE = re.compile(
    r"\b("
    r"österreich|oesterreich|austria|wien|vienna|graz|linz|salzburg|innsbruck|klagenfurt|"
    r"villach|wels|st\.\s*pölten|dornbirn|wiener\s+neustadt|steyr|feldkirch|bregenz|"
    r"leonding|klosterneuburg|baden|wolfsberg|leoben|krems|traun|amstetten|kapfenberg|"
    r"mödling|hallein|kufstein|schwechat|stockerau|waidhofen|niederösterreich|oberösterreich|"
    r"steiermark|tirol|kärnten|vorarlberg|burgenland"
    r")\b",
    re.IGNORECASE,
)

COUNTRY_NAME_TO_ISO: dict[str, str] = {
    "austria": "AT", "österreich": "AT", "oesterreich": "AT", "autriche": "AT",
    "germany": "DE", "deutschland": "DE", "allemagne": "DE",
    "france": "FR", "frankreich": "FR",
    "italy": "IT", "italien": "IT", "italie": "IT",
    "spain": "ES", "spanien": "ES", "espagne": "ES",
    "netherlands": "NL", "niederlande": "NL", "pays-bas": "NL",
    "belgium": "BE", "belgien": "BE", "belgique": "BE",
    "poland": "PL", "polen": "PL", "pologne": "PL",
    "portugal": "PT", "luxembourg": "LU", "luxemburg": "LU",
    "switzerland": "CH", "schweiz": "CH",
    "czechia": "CZ", "tschechien": "CZ", "slovakia": "SK", "slowakei": "SK",
    "hungary": "HU", "ungarn": "HU", "lithuania": "LT", "litauen": "LT",
    "sweden": "SE", "schweden": "SE", "denmark": "DK", "dänemark": "DK",
    "finland": "FI", "finnland": "FI", "united kingdom": "GB", "großbritannien": "GB",
    "ireland": "IE", "irland": "IE",
}


def normalize_country_code(raw: str | None) -> str | None:
    if not raw or not str(raw).strip():
        return None
    s = str(raw).strip()
    if len(s) == 2 and s.isalpha():
        return s.upper()
    low = s.lower()
    if low in COUNTRY_NAME_TO_ISO:
        return COUNTRY_NAME_TO_ISO[low]
    for name, code in COUNTRY_NAME_TO_ISO.items():
        if name in low:
            return code
    return None


def detect_listing_language(title: str, description_short: str | None = None) -> str:
    text = f"{title or ''} {description_short or ''}"
    scores = {
        "de": len(GERMAN_RE.findall(text)),
        "fr": len(FRENCH_RE.findall(text)),
        "it": len(ITALIAN_RE.findall(text)),
        "es": len(SPANISH_RE.findall(text)),
        "nl": len(DUTCH_RE.findall(text)),
        "pl": len(POLISH_RE.findall(text)),
    }
    best_lang = max(scores, key=lambda k: scores[k])
    if scores[best_lang] == 0:
        return "unknown"
    if best_lang != "de" and scores["de"] >= scores[best_lang]:
        return "de"
    return best_lang


def classify_vinted_origin(
    *,
    title: str,
    description_short: str | None = None,
    country_code: str | None = None,
    city: str | None = None,
    allowed_countries: tuple[str, ...] = ("AT",),
) -> tuple[str, str | None, bool, str]:
    allowed = {c.upper() for c in (allowed_countries or ("AT",))}
    lang = detect_listing_language(title, description_short)
    code = normalize_country_code(country_code)

    if code is None and city and AUSTRIAN_CITY_RE.search(city):
        code = "AT"

    if code is not None:
        is_foreign = code not in allowed
        if code == "AT":
            loc = f"{city}, AT (Vinted)" if city else "Österreich (Vinted)"
        elif is_foreign:
            loc = f"Vinted ({code} · Ausland)"
        else:
            loc = f"{city}, {code} (Vinted)" if city else f"Vinted ({code})"
        return loc, code, is_foreign, lang

    if AUSTRIAN_CITY_RE.search(f"{title} {description_short or ''}"):
        return "Österreich (Vinted)", "AT", False, "de"

    if lang in ("fr", "it", "es", "nl", "pl"):
        iso_guess = lang.upper()
        return f"Vinted ({iso_guess} · Ausland)", iso_guess, True, lang

    if lang == "de":
        return "Vinted (AT/DACH)", None, False, "de"

    return "Vinted (EU · unklar)", None, True, "unknown"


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


def matches_japan_relevance(category: str, title: str, description_short: str | None = None) -> bool:
    cat = (category or "").lower()
    hay = f"{title or ''} {description_short or ''}"

    # 1) Harte japanische Fallen (Junk, Batterien, Schutzfolien, leere Kartons) sofort raus!
    if JAPAN_JUNK_RE.search(hay):
        return False

    # 2) Club Nintendo darf alles von Club Nintendo sein (Controller, Soundtracks, Figuren, Hüllen, etc.)
    if cat == "japan_club_nintendo":
        return bool(JAPAN_CLUB_NINTENDO_RE.search(hay))

    # 3) Nicht gesuchte Konsolen (Switch, PS1-5, Xbox, Wii, N64, SNES...) hart blocken
    if JAPAN_UNWANTED_CONSOLE_RE.search(hay) and not JAPAN_TARGET_HARDWARE_RE.search(title or ""):
        return False

    if cat == "japan_consoles":
        return bool(JAPAN_TARGET_HARDWARE_RE.search(hay))
    if cat == "japan_exclusives":
        return bool(JAPAN_TARGET_HARDWARE_RE.search(hay)) and bool(JAPAN_EXCLUSIVE_MARKER_RE.search(hay))
    if cat == "japan_tech":
        return bool(JAPAN_TARGET_HARDWARE_RE.search(hay)) and bool(JAPAN_TECH_MARKER_RE.search(hay))
    if cat == "japan_games":
        return bool(JAPAN_TARGET_HARDWARE_RE.search(hay))

    return True


def matches_profile_relevance(
    profile_name: str,
    category: str,
    title: str,
    description_short: str | None = None,
) -> bool:
    pname = (profile_name or "").lower()
    cat = (category or "").lower()
    haystack = f"{title} {description_short or ''}"

    if cat.startswith("japan_"):
        return matches_japan_relevance(cat, title, description_short)

    if cat in ("books", "bluray"):
        lang = detect_listing_language(title, description_short)
        if lang in ("fr", "it", "es", "nl", "pl"):
            return False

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
