from __future__ import annotations

from app.ai_filter import AIGatekeeper
from app.config import configure_logging, get_settings


def main() -> None:
    configure_logging()
    settings = get_settings()
    gk = AIGatekeeper()

    if not gk.is_active:
        print("[HINWEIS] GEMINI_API_KEY ist in .env noch nicht gesetzt.")
        print("Hole dir kostenlos einen Key auf https://aistudio.google.com/apikey und trage ihn in .env ein.")
        return

    print(f"Teste Gemini KI-Gatekeeper mit Modell: {settings.gemini_model}\n")

    test_batches = [
        (
            "PC Hardware Schnapper (Willhaben)",
            "tech",
            [
                {
                    "id": "tech_good",
                    "platform": "willhaben",
                    "title": "ASUS Dual RTX 4070 Super 12GB OVP inkl. Rechnung",
                    "price": 390.0,
                    "score": 84,
                    "description": "Wenig genutzt, funktioniert einwandfrei, Versand moeglich.",
                },
                {
                    "id": "tech_downgrade",
                    "platform": "willhaben",
                    "title": "NVIDIA GeForce RTX 3060 12GB Gaming OC",
                    "price": 170.0,
                    "score": 82,
                    "description": "Gebrauchte Grafikkarte, Top Zustand.",
                },
                {
                    "id": "tech_bait",
                    "platform": "willhaben",
                    "title": "RTX 4080 Super EKWB Quantum Vector Wasserkühler",
                    "price": 95.0,
                    "score": 95,
                    "description": "Nur der Waterblock ohne Grafikkarte!",
                },
            ],
        ),
        (
            "Pokémon Spiele & Misspells (Willhaben)",
            "pokemon",
            [
                {
                    "id": "pkmn_good",
                    "platform": "willhaben",
                    "title": "Pokemon HeartGold Nintendo DS Deutsch komplett in OVP",
                    "price": 45.0,
                    "score": 88,
                    "description": "Original Modul, getestet, aus gepflegter Sammlung.",
                },
                {
                    "id": "pkmn_junk",
                    "platform": "willhaben",
                    "title": "Pokemon Pikachu Onesie Kinder Hausanzug warm",
                    "price": 8.0,
                    "score": 90,
                    "description": "Nur 2x getragen, super weich.",
                },
                {
                    "id": "pkmn_bait",
                    "platform": "willhaben",
                    "title": "Große Pokemon Spielesammlung - Preis pro Stück ab 5€",
                    "price": 5.0,
                    "score": 92,
                    "description": "Macht mir Angebote, Preise stehen in der Liste.",
                },
            ],
        ),
    ]

    for prof_name, cat, items in test_batches:
        print(f"=== {prof_name} ===")
        res = gk.evaluate_batch(profile_name=prof_name, category=cat, candidates=items)
        for it in items:
            d = res[it["id"]]
            tag = "KEEP  " if d.keep else "REJECT"
            print(f"  [{tag}] {it['title'][:52]:<52} -> {d.reason}")
        print()


if __name__ == "__main__":
    main()
