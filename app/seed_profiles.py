from __future__ import annotations

import logging
from sqlalchemy import delete

from app.config import configure_logging
from app.database import SessionLocal, init_db
from app.models import SearchProfile

logger = logging.getLogger(__name__)

# Erweiterter Kleidungs-Ausschluss fuer Pokemon (Spielzeug / Pluesch / Figuren bleiben erlaubt!)
POKEMON_CLOTHING_EXCLUDES: list[str] = [
    "kleidung", "bekleidung", "kinderkleidung", "kinderbekleidung",
    "anzug", "kinderanzug", "kinder anzug", "onesie", "einteiler", "overall",
    "t-shirt", "tshirt", "shirt", "pullover", "pulli", "hoodie", "sweatshirt", "sweater",
    "jacke", "weste", "mantel", "fleece", "hose", "jeans", "jogginghose", "shorts", "badehose",
    "socken", "strümpfe", "pyjama", "schlafanzug", "unterhose", "boxershorts",
    "schuhe", "sneaker", "hausschuhe", "patschen", "stiefel", "crocs", "badeschuhe",
    "mütze", "haube", "kappe", "cap", "schal", "handschuhe",
    "kostüm", "fasching", "kleid", "rock", "strampler", "bademantel",
    "bettwäsche", "handtuch", "badetuch", "trainingsanzug", "hausanzug",
    "größe", "groesse", "gr.", "gr ", "104", "110", "116", "122", "128", "134", "140", "146", "152", "158", "164",
]

POKEMON_CARD_EXCLUDES: list[str] = [
    "karte", "karten", "tcg", "booster", "display", "holo",
    "psa", "grading", "sammelkarten", "etb", "top trainer box",
]

BASE_PROFILES = [
    # --- POKEMON: SPIELE / KONSOLEN / TECHNIK ---
    {
        "name": "Pokémon Spiele, Konsolen & Technik",
        "category": "pokemon_tech",
        "platforms": ["willhaben", "vinted"],
        "keywords": (
            "pokemon spiel,pokemon switch,pokemon ds,pokemon 3ds,pokemon gameboy,"
            "pokemon gba,pokemon konsole,pokemon edition,pokemon smaragd,pokemon platin,"
            "heartgold,soulsilver,pokemon go plus"
        ),
        "exclude_keywords": POKEMON_CARD_EXCLUDES + POKEMON_CLOTHING_EXCLUDES,
        "min_price": 8.0,
        "max_price": 150.0,
        "discord_webhook_env_key": "DISCORD_WEBHOOK_POKEMON",
    },
    # --- POKEMON: ALLGEMEIN, MISSPELLS & SPIELZEUG ---
    {
        "name": "Pokémon Spiele & Misspells",
        "category": "pokemon",
        "platforms": ["willhaben", "vinted"],
        "keywords": "pokemon,pokemn,pokemo,pockemon,pokémon,pikachu",
        "exclude_keywords": POKEMON_CARD_EXCLUDES + POKEMON_CLOTHING_EXCLUDES,
        "min_price": 5.0,
        "max_price": 120.0,
        "discord_webhook_env_key": "DISCORD_WEBHOOK_POKEMON",
    },
    # --- NINTENDO DS / 3DS (< 10 EUR Schnapper) ---
    {
        "name": "Nintendo DS / 3DS Spiele (< 10€)",
        "category": "gaming",
        "platforms": ["willhaben", "vinted"],
        "keywords": "nintendo ds,nintendo 3ds,nds,3ds spiel,2ds spiel,zelda,mario,fire emblem,metroid",
        "exclude_keywords": [
            "karte", "karten", "defekt", "hülle", "leer",
            "tasche", "ladekabel", "stift", "folie",
        ],
        "min_price": 3.0,
        "max_price": 10.0,
        "discord_webhook_env_key": "DISCORD_WEBHOOK_GAMING",
    },
    # --- KONSOLEN ---
    {
        "name": "Konsolen (PS3/PS2/Xbox/Nintendo ab GC/Switch)",
        "category": "gaming",
        "platforms": ["willhaben", "vinted"],
        "keywords": (
            "ps3,ps2,playstation 3,playstation 2,playstaton,xbox 360,xbox classic,"
            "gamecube,game cube,nintendo wii,wii u,nintendo switch,switch oled,"
            "switch lite,swich"
        ),
        "exclude_keywords": [
            "ps1", "playstation 1", "psx", "n64", "nintendo 64", "snes", "nes",
            "defekt", "bastler", "karton", "ovp leer", "nur verpackung",
        ],
        "min_price": 20.0,
        "max_price": 200.0,
        "discord_webhook_env_key": "DISCORD_WEBHOOK_GAMING",
    },
    # --- HANDHELDS ---
    {
        "name": "Handhelds (GameBoy, DS, 3DS, PSP, Vita)",
        "category": "gaming",
        "platforms": ["willhaben", "vinted"],
        "keywords": "gameboy,game boy,gamboy,gba,nintendo ds,nintendo 3ds,new 3ds,2ds,psp,ps vita",
        "exclude_keywords": [
            "defekt", "bastler", "hülle", "tasche", "ladekabel",
            "karte", "karten", "folie",
        ],
        "min_price": 15.0,
        "max_price": 150.0,
        "discord_webhook_env_key": "DISCORD_WEBHOOK_GAMING",
    },
    # --- GAMING KONVOLUTE ---
    {
        "name": "Gaming Sammlungen & Konvolute",
        "category": "gaming",
        "platforms": ["willhaben", "vinted"],
        "keywords": (
            "spiele sammlung,spiele konvolut,spiele paket,konsolen konvolut,"
            "nintendo sammlung,ps2 sammlung,ps3 sammlung,handheld konvolut,dachbodenfund spiele"
        ),
        "exclude_keywords": ["karte", "karten", "tcg", "booster", "fifa", "pes"],
        "min_price": 15.0,
        "max_price": 300.0,
        "discord_webhook_env_key": "DISCORD_WEBHOOK_GAMING",
    },
    # --- CONTROLLER & ZUBEHOER ---
    {
        "name": "Original Controller & Zubehör",
        "category": "gaming",
        "platforms": ["willhaben", "vinted"],
        "keywords": "gamecube controller,dualshock 3,switch pro controller,joy con,wii u pro controller",
        "exclude_keywords": ["defekt", "drift", "hülle", "kappe", "gummi", "silikon"],
        "min_price": 5.0,
        "max_price": 45.0,
        "discord_webhook_env_key": "DISCORD_WEBHOOK_GAMING",
    },
    # --- HOME-SERVER & OFFICE MINI-PCS (Proxmox / Docker / NAS) ---
    {
        "name": "Home-Server & Office Mini-PCs",
        "category": "homeserver",
        "platforms": ["willhaben"],
        "keywords": (
            "dell optiplex,optiplex micro,lenovo thinkcentre,thinkcentre tiny,"
            "hp elitedesk,hp prodesk,elitedesk mini,prodesk mini,"
            "intel nuc,mini pc n100,fujitsu esprimo,synology nas,homeserver"
        ),
        "exclude_keywords": [
            "defekt", "bastler", "ohne cpu", "netzteil", "kabel", "halterung",
            "vesa", "standfuß", "monitor", "bildschirm", "tastatur", "maus",
            "leergehäuse", "ovp", "verpackung", "karton", "iphone", "handy",
        ],
        "min_price": 30.0,
        "max_price": 250.0,
        "discord_webhook_env_key": "DISCORD_WEBHOOK_TECH",
    },
    # --- PC HARDWARE UPGRADES (pausiert, bis exakte Build-Specs eingetragen sind -> kein Downgrade-Bloat!) ---
    {
        "name": "PC Hardware Schnapper",
        "category": "tech",
        "platforms": ["willhaben"],
        "keywords": "geforce rtx 40,geforce rtx 50,radeon rx 7,radeon rx 9,ryzen 7,ryzen 9,nvme 2tb,nvme 4tb",
        "exclude_keywords": [
            "defekt", "bastler", "ovp", "verpackung", "karton", "lüfter", "kabel",
            "halskette", "schmuck", "kette", "ohrringe", "armband",
            "münze", "münzen", "mikrofon", "podcast", "iphone", "handy",
        ],
        "min_price": 50.0,
        "max_price": 600.0,
        "is_active_override": False,
        "discord_webhook_env_key": "DISCORD_WEBHOOK_TECH",
    },
    # --- STEPHEN KING ---
    {
        "name": "Stephen King Pakete & Sammlungen",
        "category": "books",
        "platforms": ["willhaben", "vinted"],
        "keywords": (
            "stephen king paket,stephen king konvolut,stephen king sammlung,"
            "steven king,stefen king,stephen king bücher"
        ),
        "exclude_keywords": ["hörbuch", "cd", "dvd"],
        "min_price": 5.0,
        "max_price": 80.0,
        "discord_webhook_env_key": "DISCORD_WEBHOOK_BOOKS",
    },
    # --- MANGA ---
    {
        "name": "Manga Sammlungen & One Piece",
        "category": "books",
        "platforms": ["willhaben", "vinted"],
        "keywords": "one piece manga,manga sammlung,manga konvolut,manga paket,manga komplett,onepiece manga",
        "exclude_keywords": ["figur", "poster", "karte", "karten", "schlüsselanhänger"],
        "min_price": 10.0,
        "max_price": 200.0,
        "discord_webhook_env_key": "DISCORD_WEBHOOK_BOOKS",
    },
    # --- BLU-RAY ---
    {
        "name": "Blu-ray Sammlungen & Konvolute",
        "category": "bluray",
        "platforms": ["willhaben", "vinted"],
        "keywords": (
            "blu-ray sammlung,bluray sammlung,blu ray konvolut,bluray paket,"
            "blu-ray box,steelbook sammlung,4k uhd paket"
        ),
        "exclude_keywords": ["leere hülle", "nur hülle", "dvd"],
        "min_price": 8.0,
        "max_price": 100.0,
        "discord_webhook_env_key": "DISCORD_WEBHOOK_BLURAY",
    },
]


def seed_production_profiles(activate_vinted: bool = False) -> int:
    init_db()
    with SessionLocal() as db:
        deleted = db.execute(delete(SearchProfile)).rowcount
        logger.info("Alte Suchprofile geloescht: %s", deleted)

        count = 0
        for item in BASE_PROFILES:
            for platform in item["platforms"]:
                if "is_active_override" in item:
                    is_active = bool(item["is_active_override"])
                else:
                    is_active = True if platform != "vinted" else activate_vinted
                profile = SearchProfile(
                    name=f"{item['name']} ({platform.capitalize()})",
                    category=item["category"],
                    platform=platform,
                    keywords=item["keywords"],
                    exclude_keywords=list(item["exclude_keywords"]),
                    min_price=item.get("min_price"),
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
            "ERFOLG: %d Suchprofile sauber in UTF-8 eingetragen.",
            count,
        )
        return count


if __name__ == "__main__":
    configure_logging()
    seed_production_profiles(activate_vinted=False)
