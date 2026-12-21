from __future__ import annotations

from app.ai_filter import AIGatekeeper
from app.config import configure_logging, get_settings


def main() -> None:
    configure_logging()
    settings = get_settings()
    gk = AIGatekeeper()

    if not gk.is_active:
        print("[HINWEIS] GEMINI_API_KEY ist in .env noch nicht gesetzt.")
        return

    print(f"Teste Gemini KI-Gatekeeper + SUPER-HOT Kurator ({settings.gemini_model})\n")

    test_batches = [
        (
            "PC Hardware Schnapper (Willhaben)",
            "tech",
            [
                {
                    "id": "tech_super_hot",
                    "platform": "willhaben",
                    "title": "ASUS Dual RTX 4070 Super 12GB OVP voll funktionsfähig",
                    "price": 260.0,
                    "score": 96,
                    "description": "Upgrade wegen Wechsel auf 5090, komplett mit OVP & Rechnung, Abholung oder PayLivery.",
                },
                {
                    "id": "tech_normal_ok",
                    "platform": "willhaben",
                    "title": "MSI RTX 4070 Super 12GB Gaming X Slim",
                    "price": 490.0,
                    "score": 76,
                    "description": "Gebraucht, funktioniert einwandfrei.",
                },
                {
                    "id": "tech_reject",
                    "platform": "willhaben",
                    "title": "NVIDIA GeForce RTX 3060 12GB Gaming OC",
                    "price": 170.0,
                    "score": 82,
                    "description": "Gebrauchte Grafikkarte, Top Zustand.",
                },
            ],
        ),
        (
            "Pokémon Spiele & Misspells (Willhaben)",
            "pokemon",
            [
                {
                    "id": "pkmn_super_hot",
                    "platform": "willhaben",
                    "title": "Pokemon HeartGold Nintendo DS Deutsch komplett in OVP mit Pokewalker",
                    "price": 25.0,
                    "score": 97,
                    "description": "Original aus der Kindheit, getestet, alles dabei.",
                },
                {
                    "id": "pkmn_normal_ok",
                    "platform": "willhaben",
                    "title": "Pokemon Karmesin Nintendo Switch mit Hülle",
                    "price": 32.0,
                    "score": 78,
                    "description": "Einwandfrei, Versand möglich.",
                },
                {
                    "id": "pkmn_reject",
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
            if not d.keep:
                tag = "REJECT   "
            elif d.super_hot:
                tag = "SUPER-HOT"
            else:
                tag = "KEEP     "
            extra = f" | PITCH: {d.super_hot_pitch}" if d.super_hot_pitch else ""
            print(f"  [{tag}] {it['title'][:46]:<46} ({it['price']:>5.0f}€) -> {d.reason}{extra}")
        print()


if __name__ == "__main__":
    main()
