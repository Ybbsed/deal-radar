from __future__ import annotations

import logging
from sqlalchemy import delete

from app.config import configure_logging
from app.database import SessionLocal, init_db
from app.models import SearchProfile

logger = logging.getLogger(__name__)

# Sauber als UTF-8 Datei im Repo: keine PowerShell-Pipe-Encoding-Fehler und
# exclude_keywords korrekt als Python-Liste (JSON-Array in Postgres).
BASE_PROFILES = [
    {
        "name": "Pokémon Spiele & Misspells",
        "category": "pokemon",
        "platforms": ["willhaben", "vinted"],
        "keywords": "pokemon,pokemn,pokemo,pockemon,pokémon,pikachu,smaragd,platin,heartgold,soulsilver",
        "exclude_keywords": [
            "karte", "karten", "tcg", "booster", "display", "holo",
            "psa", "grading", "plüsch", "figur", "sammelkarten",
        ],
        "max_price": 120.0,
        "discord_webhook_env_key": "DISCORD_WEBHOOK_POKEMON",
    },
    {
        "name": "Nintendo DS / 3DS Spiele (< 10€)",
        "category": "gaming",
        "platforms": ["willhaben", "vinted"],
        "keywords": "nintendo ds,nintendo 3ds,nds,3ds spiel,2ds spiel,zelda,mario,fire emblem,metroid",
        "exclude_keywords": [
            "karte", "karten", "defekt", "hülle", "leer",
            "tasche", "ladekabel", "stift", "folie",
        ],
        "max_price": 10.0,
        "discord_webhook_env_key": "DISCORD_WEBHOOK_GAMING",
    },
    {
        "name": "Konsolen (PS3/PS2/Xbox/Nintendo ab GC/Switch)",
        "category": "gaming",
        "platforms": ["willhaben", "vinted"],
        "keywords": (
            "ps3,ps2,playstation 3,playstation 2,playstaton,xbox 360,xbox classic,"
            "gamecube,game cube,nintendo wii,wii u,nintendo switch,switch oled,"
            "switch lite,swich,konsole"
        ),
        "exclude_keywords": [
            "ps1", "playstation 1", "psx", "n64", "nintendo 64", "snes", "nes",
            "defekt", "bastler", "karton", "ovp leer", "nur verpackung",
        ],
        "max_price": 200.0,
        "discord_webhook_env_key": "DISCORD_WEBHOOK_GAMING",
    },
    {
        "name": "Handhelds (GameBoy, DS, 3DS, PSP, Vita)",
        "category": "gaming",
        "platforms": ["willhaben", "vinted"],
        "keywords": "gameboy,game boy,gamboy,gba,nintendo ds,nintendo 3ds,new 3ds,2ds,psp,ps vita",
        "exclude_keywords": [
            "defekt", "bastler", "hülle", "tasche", "ladekabel",
            "karte", "karten", "folie",
        ],
        "max_price": 150.0,
        "discord_webhook_env_key": "DISCORD_WEBHOOK_GAMING",
    },
    {
        "name": "Gaming Sammlungen & Konvolute",
        "category": "gaming",
        "platforms": ["willhaben", "vinted"],
        "keywords": (
            "spiele sammlung,spiele konvolut,spiele paket,konsolen konvolut,"
            "nintendo sammlung,ps2 sammlung,ps3 sammlung,handheld konvolut,dachbodenfund spiele"
        ),
        "exclude_keywords": ["karte", "karten", "tcg", "booster", "fifa", "pes"],
        "max_price": 300.0,
        "discord_webhook_env_key": "DISCORD_WEBHOOK_GAMING",
    },
    {
        "name": "Original Controller & Zubehör",
        "category": "gaming",
        "platforms": ["willhaben", "vinted"],
        "keywords": "gamecube controller,dualshock 3,switch pro controller,joy con,wii u pro controller",
        "exclude_keywords": ["defekt", "drift", "hülle", "kappe", "gummi", "silikon"],
        "max_price": 45.0,
        "discord_webhook_env_key": "DISCORD_WEBHOOK_GAMING",
    },
    {
        "name": "PC Hardware Schnapper",
        "category": "tech",
        "platforms": ["willhaben"],
        "keywords": "grafikkarte,rtx,radeon rx,ryzen,gaming pc,ddr4,ddr5,nvme ssd,mainboard",
        "exclude_keywords": ["defekt", "bastler", "ovp", "verpackung", "karton", "lüfter", "kabel"],
        "max_price": 400.0,
        "discord_webhook_env_key": "DISCORD_WEBHOOK_TECH",
    },
    {
        "name": "Stephen King Pakete & Sammlungen",
        "category": "books",
        "platforms": ["willhaben", "vinted"],
        "keywords": (
            "stephen king paket,stephen king konvolut,stephen king sammlung,"
            "steven king,stefen king,stephen king bücher"
        ),
        "exclude_keywords": ["hörbuch", "cd", "dvd"],
        "max_price": 80.0,
        "discord_webhook_env_key": "DISCORD_WEBHOOK_BOOKS",
    },
    {
        "name": "Manga Sammlungen & One Piece",
        "category": "books",
        "platforms": ["willhaben", "vinted"],
        "keywords": "one piece manga,manga sammlung,manga konvolut,manga paket,manga komplett,onepiece manga",
        "exclude_keywords": ["figur", "poster", "karte", "karten", "schlüsselanhänger"],
        "max_price": 200.0,
        "discord_webhook_env_key": "DISCORD_WEBHOOK_BOOKS",
    },
    {
        "name": "Blu-ray Sammlungen & Konvolute",
        "category": "bluray",
        "platforms": ["willhaben", "vinted"],
        "keywords": (
            "blu-ray sammlung,bluray sammlung,blu ray konvolut,bluray paket,"
            "blu-ray box,steelbook sammlung,4k uhd paket"
        ),
        "exclude_keywords": ["leere hülle", "nur hülle"],
        "max_price": 100.0,
        "discord_webhook_env_key": "DISCORD_WEBHOOK_BLURAY",
    },
]


def seed_production_profiles(activate_vinted: bool = False) -> int:
    """
    Ersetzt bestehende SearchProfile-Eintraege durch die 19 sauberen UTF-8 Profile.
    Vinted-Profile werden standardmaessig pausiert (is_active=False), bis der
    VintedAdapter implementiert ist, damit die scan_logs sauber bleiben.
    """
    init_db()
    with SessionLocal() as db:
        deleted = db.execute(delete(SearchProfile)).rowcount
        logger.info("Alte Suchprofile geloescht: %s", deleted)

        count = 0
        for item in BASE_PROFILES:
            for platform in item["platforms"]:
                is_active = True if platform != "vinted" else activate_vinted
                profile = SearchProfile(
                    name=f"{item['name']} ({platform.capitalize()})",
                    category=item["category"],
                    platform=platform,
                    keywords=item["keywords"],
                    exclude_keywords=list(item["exclude_keywords"]),
                    max_price=item["max_price"],
                    reference_source="db_median",
                    scan_interval_min=15,
                    is_active=is_active,
                    discord_webhook_env_key=item["discord_webhook_env_key"],
                    min_score_for_alert=70,
                )
                db.add(profile)
                count += 1
        db.commit()
        logger.info(
            "ERFOLG: %d Suchprofile sauber in UTF-8 eingetragen (Willhaben=aktiv, Vinted=%s).",
            count,
            "aktiv" if activate_vinted else "pausiert",
        )
        return count


if __name__ == "__main__":
    configure_logging()
    seed_production_profiles(activate_vinted=False)
