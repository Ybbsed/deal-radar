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

    print(f"Teste Gemini KI-Gatekeeper + SUPER-HOT + Auslands-Vinted ({settings.gemini_model})\n")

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
                    "description": "Upgrade wegen Wechsel auf 5090, komplett mit OVP & Rechnung.",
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
            "Handhelds (GameBoy, DS, 3DS, PSP, Vita) (Vinted)",
            "gaming",
            [
                {
                    "id": "vinted_fr_normal",
                    "platform": "vinted",
                    "title": "Nintendo 3DS bleu en bon état avec chargeur",
                    "price": 115.0,
                    "score": 78,
                    "description": "Console 3DS vendue avec chargeur, fonctionne bien.",
                    "is_foreign": True,
                    "location": "Vinted (FR · Ausland)",
                    "country_code": "FR",
                },
                {
                    "id": "vinted_fr_super_hot",
                    "platform": "vinted",
                    "title": "New Nintendo 3DS XL Majora's Mask Edition complète en boîte très bon état",
                    "price": 110.0,
                    "score": 96,
                    "description": "Console édition limitée complète avec boîte, fonctionne parfaitement, écrans nickel.",
                    "is_foreign": True,
                    "location": "Vinted (FR · Ausland)",
                    "country_code": "FR",
                },
                {
                    "id": "vinted_fr_book_junk",
                    "platform": "vinted",
                    "title": "Pokemon Platine Version Française Nintendo DS complet",
                    "price": 65.0,
                    "score": 82,
                    "description": "Jeu en français uniquement.",
                    "is_foreign": True,
                    "location": "Vinted (FR · Ausland)",
                    "country_code": "FR",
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
