from __future__ import annotations

import logging
from sqlalchemy import delete

from app.config import configure_logging
from app.database import SessionLocal, init_db
from app.models import SearchProfile

logger = logging.getLogger(__name__)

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
    "karte", "karten", "carte", "cartes", "card", "cards", "tcg", "booster",
    "display", "holo", "psa", "grading", "gradée", "gradata", "sammelkarten",
    "etb", "top trainer box", "vmax", "vstar", "full art", "alt art",
    "fan-art", "fanart", "orica", "bustina", "coffret dresseur",
]

BOOK_JUNK_EXCLUDES: list[str] = [
    "hörbuch", "hoerbuch", "cd", "dvd", "esoterik", "astrologie", "horoskop",
    "tarot", "engel", "chakra", "reiki", "homöopathie", "biografie", "biographie",
    "kochbuch", "diät", "abnehmen", "ratgeber", "schulbuch", "lehrbuch", "lexikon",
    "kalender", "zeitschrift", "magazin",
]

AUCTION_EXCLUDES: list[str] = [
    "schrott", "defekt", "bastler", "ersatzteil", "leer", "leerkarton", "ohne inhalt",
]

JAPAN_BASE_EXCLUDES: list[str] = [
    "ジャンク", "部品取り", "動作未確認", "通電不可", "起動不可", "破損", "液晶割れ",
    "箱のみ", "空箱", "説明書のみ", "バッテリー", "保護フィルム", "ガラスフィルム",
    "シリコンカバー", "互換品", "社外品", "修理",
]

WISHLIST_BASE_EXCLUDES: list[str] = [
    "defekt", "bastler", "repro", "fake", "bootleg", "leere hülle", "nur hülle", "ohne spiel", "ohne disc",
]

BASE_PROFILES = [
    # --- POKEMON (AT/EU) ---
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
    # --- GAMING (AT/EU) ---
    {
        "name": "Nintendo DS / 3DS Spiele (< 10€)",
        "category": "gaming",
        "platforms": ["willhaben", "vinted"],
        "keywords": "nintendo ds,nintendo 3ds,nds,3ds spiel,2ds spiel,zelda,mario,fire emblem,metroid",
        "exclude_keywords": [
            "karte", "karten", "carte", "cartes", "defekt", "hülle", "leer",
            "tasche", "ladekabel", "stift", "folie",
        ],
        "min_price": 3.0,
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
    {
        "name": "Handhelds (GameBoy, DS, 3DS, PSP, Vita)",
        "category": "gaming",
        "platforms": ["willhaben", "vinted"],
        "keywords": "gameboy,game boy,gamboy,gba,nintendo ds,nintendo 3ds,new 3ds,2ds,psp,ps vita",
        "exclude_keywords": [
            "defekt", "bastler", "hülle", "tasche", "ladekabel",
            "karte", "karten", "carte", "cartes", "folie",
        ],
        "min_price": 15.0,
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
        "exclude_keywords": ["karte", "karten", "carte", "cartes", "tcg", "booster", "fifa", "pes"],
        "min_price": 15.0,
        "max_price": 300.0,
        "discord_webhook_env_key": "DISCORD_WEBHOOK_GAMING",
    },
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
    # --- HOME-SERVER & PC UPGRADES ---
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
    {
        "name": "PC Hardware Schnapper",
        "category": "tech",
        "platforms": ["willhaben"],
        "keywords": (
            "rtx 4070 super,rtx 4070 ti,rtx 4080,rtx 4090,rtx 5070,rtx 5080,"
            "rx 7900 xt,rx 7900 xtx,rx 9070 xt,"
            "ryzen 7800x3d,ryzen 9800x3d,am5 bundle,nvme 2tb,nvme 4tb"
        ),
        "exclude_keywords": [
            "defekt", "bastler", "ovp", "verpackung", "karton", "lüfter", "kabel",
            "wasserkühler", "waterblock", "ekwb", "halterung", "riser",
            "halskette", "schmuck", "münze", "mikrofon", "iphone", "handy", "laptop", "notebook",
        ],
        "min_price": 80.0,
        "max_price": 950.0,
        "is_active_override": True,
        "discord_webhook_env_key": "DISCORD_WEBHOOK_TECH",
    },
    # --- BUECHER & MANGA ---
    {
        "name": "Stephen King Pakete & Sammlungen",
        "category": "books",
        "platforms": ["willhaben", "vinted"],
        "keywords": (
            "stephen king paket,stephen king konvolut,stephen king sammlung,"
            "steven king,stefen king,stephen king bücher"
        ),
        "exclude_keywords": BOOK_JUNK_EXCLUDES,
        "min_price": 5.0,
        "max_price": 80.0,
        "discord_webhook_env_key": "DISCORD_WEBHOOK_BOOKS",
    },
    {
        "name": "Manga Sammlungen & One Piece",
        "category": "books",
        "platforms": ["willhaben", "vinted"],
        "keywords": "one piece manga,manga sammlung,manga konvolut,manga paket,manga komplett,onepiece manga",
        "exclude_keywords": ["figur", "poster", "karte", "karten", "carte", "schlüsselanhänger"] + BOOK_JUNK_EXCLUDES,
        "min_price": 10.0,
        "max_price": 200.0,
        "discord_webhook_env_key": "DISCORD_WEBHOOK_BOOKS",
    },
    {
        "name": "Gefragte Bücher & Bestseller (Whitelist)",
        "category": "books",
        "platforms": ["willhaben"],
        "keywords": (
            "brandon sanderson,terry pratchett,herr der ringe buch,dune buch,"
            "warhammer 40k buch,horus heresy,cixin liu,witcher buch,fantasy bücher paket"
        ),
        "exclude_keywords": BOOK_JUNK_EXCLUDES + ["spiel", "ps4", "ps5", "switch", "blu-ray", "figur", "lego"],
        "min_price": 5.0,
        "max_price": 90.0,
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
    # --- AUKTIONEN & LIQUIDIERUNGEN (AT/DE) ---
    {
        "name": "Aurena Liquidierungen: IT, Mini-PCs & Elektronik",
        "category": "auctions",
        "platforms": ["aurena"],
        "keywords": "laptop,notebook,pc,thinkpad,optiplex,apple,macbook,monitor,server,nas,playstation,nintendo",
        "exclude_keywords": AUCTION_EXCLUDES,
        "min_price": 10.0,
        "max_price": 600.0,
        "scan_interval_min": 20,
        "discord_webhook_env_key": "DISCORD_WEBHOOK_AUCTIONS",
    },
    {
        "name": "Aurena Liquidierungen: Restposten, Werkzeug & Flipping-Lose",
        "category": "auctions",
        "platforms": ["aurena"],
        "keywords": "restposten,konvolut,makita,bosch,milwaukee,lego,pokemon,kamera,fahrrad,palette",
        "exclude_keywords": AUCTION_EXCLUDES,
        "min_price": 10.0,
        "max_price": 600.0,
        "scan_interval_min": 20,
        "discord_webhook_env_key": "DISCORD_WEBHOOK_AUCTIONS",
    },
    {
        "name": "Karner & Dechow: Konkurs-IT, Technik & Werkzeuge",
        "category": "auctions",
        "platforms": ["karner_dechow"],
        "keywords": "laptop,pc,computer,server,apple,werkzeug,makita,restposten,konvolut",
        "exclude_keywords": AUCTION_EXCLUDES,
        "min_price": 10.0,
        "max_price": 600.0,
        "scan_interval_min": 30,
        "discord_webhook_env_key": "DISCORD_WEBHOOK_AUCTIONS",
    },
    {
        "name": "Dorotheum Online: Technik, Uhren & Sammler-Lose",
        "category": "auctions",
        "platforms": ["dorotheum"],
        "keywords": "kamera,leica,apple,macbook,uhr,seiko,tissot,lego,konsole,münze",
        "exclude_keywords": AUCTION_EXCLUDES,
        "min_price": 20.0,
        "max_price": 600.0,
        "scan_interval_min": 30,
        "discord_webhook_env_key": "DISCORD_WEBHOOK_AUCTIONS",
    },
    {
        "name": "Justiz-Auktion (0% Aufgeld!): IT, Gaming & Elektronik",
        "category": "auctions",
        "platforms": ["justiz_auktion"],
        "keywords": "playstation,nintendo,switch,laptop,macbook,iphone,grafikkarte,pc,makita",
        "exclude_keywords": AUCTION_EXCLUDES,
        "min_price": 10.0,
        "max_price": 500.0,
        "scan_interval_min": 30,
        "discord_webhook_env_key": "DISCORD_WEBHOOK_AUCTIONS",
    },
    {
        "name": "Zoll-Auktion (0% Aufgeld!): Behörden-IT, Mini-PCs & Technik",
        "category": "auctions",
        "platforms": ["zoll_auktion"],
        "keywords": "thinkcentre,optiplex,elitedesk,thinkpad,notebook,laptop,apple,nintendo,werkzeug",
        "exclude_keywords": AUCTION_EXCLUDES,
        "min_price": 10.0,
        "max_price": 500.0,
        "scan_interval_min": 30,
        "discord_webhook_env_key": "DISCORD_WEBHOOK_AUCTIONS",
    },
    # --- JAPAN IMPORT (ZenMarket) ---
    {
        "name": "JP Consoles: 3DS / 2DS Familie (inkl. New 3DS LL & 2DS LL)",
        "category": "japan_consoles",
        "platforms": ["zenmarket"],
        "keywords": (
            "New 3DS LL 本体,New 2DS LL 本体,New ニンテンドー3DS 本体,"
            "ニンテンドー3DS LL 本体,ニンテンドー2DS 本体,ニンテンドー3DS 本体"
        ),
        "exclude_keywords": JAPAN_BASE_EXCLUDES,
        "min_price": 20.0,
        "max_price": 240.0,
        "scan_interval_min": 20,
        "discord_webhook_env_key": "DISCORD_WEBHOOK_JAPAN_CONSOLES",
    },
    {
        "name": "JP Consoles: DS / GBA / Micro & GameCube",
        "category": "japan_consoles",
        "platforms": ["zenmarket"],
        "keywords": (
            "ゲームキューブ 本体,ゲームボーイアドバンスSP 本体,ゲームボーイミクロ 本体,"
            "ニンテンドーDS Lite 本体,ニンテンドーDSi LL 本体,ゲームボーイカラー 本体"
        ),
        "exclude_keywords": JAPAN_BASE_EXCLUDES,
        "min_price": 15.0,
        "max_price": 220.0,
        "scan_interval_min": 25,
        "discord_webhook_env_key": "DISCORD_WEBHOOK_JAPAN_CONSOLES",
    },
    {
        "name": "JP Consoles: PS Vita (PCH-1000 / PCH-2000)",
        "category": "japan_consoles",
        "platforms": ["zenmarket"],
        "keywords": "PS Vita PCH-2000 本体,PS Vita PCH-1000 本体,PSVita 本体 美品",
        "exclude_keywords": JAPAN_BASE_EXCLUDES,
        "min_price": 30.0,
        "max_price": 200.0,
        "scan_interval_min": 25,
        "discord_webhook_env_key": "DISCORD_WEBHOOK_JAPAN_CONSOLES",
    },
    {
        "name": "JP Games: 3DS / DS / GBA / GameCube & Vita Sammler-Spiele",
        "category": "japan_games",
        "platforms": ["zenmarket"],
        "keywords": (
            "ポケモン 3DS ソフト まとめ,ゲームキューブ ソフト まとめ,ゲームボーイアドバンス ソフト 箱説,"
            "ゼルダ 3DS ソフト,ファイアーエムブレム 3DS 限定,PS Vita ソフト 限定版"
        ),
        "exclude_keywords": JAPAN_BASE_EXCLUDES,
        "min_price": 10.0,
        "max_price": 160.0,
        "scan_interval_min": 30,
        "discord_webhook_env_key": "DISCORD_WEBHOOK_JAPAN_GAMES",
    },
    {
        "name": "JP Tech: GameCube Controller, WaveBird, GB Player & Vita Zubehör",
        "category": "japan_tech",
        "platforms": ["zenmarket"],
        "keywords": (
            "ウェーブバード ゲームキューブ,ゲームボーイプレーヤー スタートアップディスク,"
            "ゲームキューブ コントローラー オレンジ,ゲームキューブ コントローラー エメラルド,"
            "PS Vita メモリーカード 64GB,New 3DS 充電台 純正"
        ),
        "exclude_keywords": JAPAN_BASE_EXCLUDES,
        "min_price": 10.0,
        "max_price": 160.0,
        "scan_interval_min": 30,
        "discord_webhook_env_key": "DISCORD_WEBHOOK_JAPAN_TECH",
    },
    {
        "name": "JP Club Nintendo Exclusives (クラブニンテンドー)",
        "category": "japan_club_nintendo",
        "platforms": ["zenmarket"],
        "keywords": (
            "クラブニンテンドー ゲームキューブ コントローラー,クラブニンテンドー ゲームウォッチ,"
            "クラブニンテンドー 3DS,クラブニンテンドー 非売品,クラブニンテンドー サウンドトラック"
        ),
        "exclude_keywords": JAPAN_BASE_EXCLUDES,
        "min_price": 10.0,
        "max_price": 240.0,
        "scan_interval_min": 25,
        "discord_webhook_env_key": "DISCORD_WEBHOOK_JAPAN_CLUB_NINTENDO",
    },
    {
        "name": "JP Exclusives: Limited Editions (3DS/2DS, GBA, GameCube & Vita)",
        "category": "japan_exclusives",
        "platforms": ["zenmarket"],
        "keywords": (
            "New 3DS LL 限定,New 2DS LL 限定,ポケモンセンター 限定 3DS,ゼルダ 3DS LL,"
            "ゲームキューブ オレンジ 本体,ゲームキューブ シンフォニック,PS Vita 限定版 本体,パナソニック Q"
        ),
        "exclude_keywords": JAPAN_BASE_EXCLUDES,
        "min_price": 25.0,
        "max_price": 320.0,
        "scan_interval_min": 20,
        "discord_webhook_env_key": "DISCORD_WEBHOOK_JAPAN_EXCLUSIVES",
    },
    # ==========================================================================
    # --- WISHLIST SNIPER (Routet EXKLUSIV in DISCORD_WEBHOOK_SUPER_HOT!) ---
    # ==========================================================================
    {
        "name": "Wishlist Sniper: Serien Komplettboxen (Blu-ray & 4K)",
        "category": "wishlist",
        "platforms": ["willhaben"],
        "keywords": (
            "game of thrones komplettbox,breaking bad komplettbox,better call saul komplettbox,"
            "sopranos komplettbox,peaky blinders komplettbox,dexter komplettbox,vikings komplettbox,"
            "sherlock komplettbox,hannibal blu-ray,suits komplettbox,chernobyl blu-ray,"
            "the boys blu-ray,attack on titan blu-ray,death note blu-ray,"
            "fullmetal alchemist blu-ray,steins gate blu-ray"
        ),
        "exclude_keywords": WISHLIST_BASE_EXCLUDES,
        "min_price": 4.0,
        "max_price": 75.0,
        "scan_interval_min": 20,
        "discord_webhook_env_key": "DISCORD_WEBHOOK_SUPER_HOT",
    },
    {
        "name": "Wishlist Sniper: DVD-Sitcoms & 4K Film-Boxen",
        "category": "wishlist",
        "platforms": ["willhaben"],
        "keywords": (
            "how i met your mother komplettbox,scrubs komplettbox,the office komplettbox,"
            "modern family komplettbox,herr der ringe 4k,dark knight trilogie 4k,der pate 4k,"
            "dune 4k,matrix trilogie 4k,zurück in die zukunft 4k,sieben 4k,fight club 4k,"
            "interstellar 4k,inception 4k,blade runner 2049 4k,oppenheimer 4k,oldboy 4k,shining 4k"
        ),
        "exclude_keywords": WISHLIST_BASE_EXCLUDES,
        "min_price": 3.0,
        "max_price": 26.0,
        "scan_interval_min": 25,
        "discord_webhook_env_key": "DISCORD_WEBHOOK_SUPER_HOT",
    },
    {
        "name": "Wishlist Sniper: PS2, PS3 & DS/3DS Grails",
        "category": "wishlist",
        "platforms": ["willhaben"],
        "keywords": (
            "need for speed ps2,gta san andreas ps2,god of war ps2,ratchet clank ps2,"
            "jak daxter ps2,shadow of the colossus ps2,last of us ps3,fallout new vegas ps3,"
            "oblivion ps3,mass effect trilogie ps3,bioshock ps3,metal gear solid 4 ps3,"
            "dead space ps3,professor layton ds,phoenix wright ds,hotel dusk ds,ghost trick ds,"
            "zelda phantom hourglass,zelda spirit tracks,zelda ocarina of time 3d,"
            "zelda majoras mask 3d,pokemon erkundungsteam himmel,pokemon ranger ds"
        ),
        "exclude_keywords": WISHLIST_BASE_EXCLUDES,
        "min_price": 2.0,
        "max_price": 72.0,
        "scan_interval_min": 20,
        "discord_webhook_env_key": "DISCORD_WEBHOOK_SUPER_HOT",
    },
    {
        "name": "Wishlist Sniper: Vinted AT Grails",
        "category": "wishlist",
        "platforms": ["vinted"],
        "keywords": (
            "game of thrones komplettbox,breaking bad komplettbox,better call saul blu-ray,"
            "herr der ringe 4k,professor layton ds,phoenix wright ds,ghost trick ds,"
            "zelda spirit tracks,zelda majoras mask 3d,shadow of the colossus ps2,"
            "pokemon heartgold,pokemon soulsilver,pokemon platin,pokemon schwarz 2,pokemon weiss 2"
        ),
        "exclude_keywords": WISHLIST_BASE_EXCLUDES,
        "min_price": 3.0,
        "max_price": 72.0,
        "scan_interval_min": 25,
        "discord_webhook_env_key": "DISCORD_WEBHOOK_SUPER_HOT",
    },
]


def seed_production_profiles(activate_vinted: bool = True) -> int:
    init_db()
    with SessionLocal() as db:
        deleted = db.execute(delete(SearchProfile)).rowcount
        logger.info("Alte Suchprofile geloescht: %s", deleted)

        count = 0
        for item in BASE_PROFILES:
            for platform in item["platforms"]:
                if "is_active_override" in item:
                    is_active = bool(item["is_active_override"])
                elif platform == "vinted":
                    is_active = activate_vinted
                else:
                    is_active = True
                profile = SearchProfile(
                    name=f"{item['name']} ({platform.capitalize()})",
                    category=item["category"],
                    platform=platform,
                    keywords=item["keywords"],
                    exclude_keywords=list(item["exclude_keywords"]),
                    min_price=item.get("min_price"),
                    max_price=item["max_price"],
                    reference_source="db_median",
                    scan_interval_min=int(item.get("scan_interval_min", 15)),
                    is_active=is_active,
                    discord_webhook_env_key=item["discord_webhook_env_key"],
                    min_score_for_alert=70,
                )
                db.add(profile)
                count += 1
        db.commit()
        logger.info("ERFOLG: %d Suchprofile eingetragen.", count)
        return count


if __name__ == "__main__":
    configure_logging()
    seed_production_profiles(activate_vinted=True)
