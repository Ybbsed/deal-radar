from __future__ import annotations

from app.ai_filter import AIGatekeeper
from app.config import configure_logging
from app.wishlist_sniper import load_wishlist_config, match_wishlist_listing


def main() -> None:
    configure_logging()
    cfg = load_wishlist_config()
    items = cfg.get("items") or []
    print(f"=== 1) app/wishlist.json geladen: {len(items)} Eintraege ===\n")

    cases = [
        ("Game of Thrones Komplettbox Staffel 1-8 Blu-ray Deutsch", "Alle 8 Staffeln komplett, top Zustand", 18.0, "willhaben", True),
        ("Game of Thrones 4K UHD Komplettbox S1-S8", "Deutsche Ausgabe komplett", 49.0, "willhaben", True),
        ("Pokemon Platin Edition Nintendo DS OVP mit Anleitung", "Original PAL Deutsch CIB", 45.0, "willhaben", True),
        ("Shadow of the Colossus PS2 Pappschuber CIB", "Komplett mit Anleitung & Karten", 10.0, "willhaben", True),
        ("Interstellar 4K UHD Blu-ray Deutsch", "Wie neu", 6.0, "willhaben", True),
        ("How I Met Your Mother Komplettbox Staffel 1-9 DVD", "Komplett Deutsch", 9.0, "willhaben", True),
        ("Professor Layton vs Phoenix Wright 3DS OVP", "Komplett Deutsch CIB", 30.0, "willhaben", True),
        ("Game of Thrones Komplettbox Staffel 1-8 Blu-ray", "Wie neu", 35.0, "willhaben", False),
        ("Game of Thrones Komplettbox Staffel 1-8 DVD", "Alle Staffeln DVD", 12.0, "willhaben", False),
        ("Game of Thrones Staffel 1 Blu-ray", "Nur Staffel 1", 5.0, "willhaben", False),
        ("Interstellar Blu-ray Deutsch", "Normale Blu-ray, kein 4K", 4.0, "willhaben", False),
        ("Pokemon Platin Nintendo DS loses Modul ohne OVP", "Nur Modul", 40.0, "willhaben", False),
        ("Pokemon HeartGold DS OVP", "1 € VB macht mir realistische Angebote", 1.0, "willhaben", False),
        ("Pokemon HeartGold DS Repro neu", "Nachdruck funktioniert top", 25.0, "willhaben", False),
        ("Mindhunter Komplettbox Blu-ray", "Staffel 1-2", 15.0, "willhaben", False),
        ("Need for Speed Most Wanted PS3", "2012 Version", 4.0, "willhaben", False),
        ("Jeu Nintendo DS Zelda Spirit Tracks complet en boite", "Tres bon etat", 12.0, "vinted", False),
    ]

    print("=== 2) Lokaler Brutal-Filter Check ===")
    ok = 0
    for title, desc, price, plat, expect in cases:
        m = match_wishlist_listing(title=title, description_short=desc, price=price, platform=plat)
        got = m is not None
        status = "OK  " if got == expect else "FAIL"
        if got == expect:
            ok += 1
        detail = f"MATCH: {m.item_title} (Limit ≤ {m.limit_eur:.0f}€, {m.matched_format})" if m else "BLOCKED"
        print(f"  [{status}] {price:>5.1f}€ | {title[:48]:<48} -> {detail}")
    print(f"Ergebnis: {ok}/{len(cases)} korrekt.\n")

    gk = AIGatekeeper()
    if gk.is_active:
        print("=== 3) Gemini VIP-Sniper Verifier Check ===")
        cands = [
            {
                "id": "wl_real",
                "wishlist_title": "Game of Thrones – Komplettbox (S1–S8)",
                "criteria": "4K UHD (≤ 55 €) oder Blu-ray (≤ 20 €), DE-Release, Komplettbox S1–S8",
                "limit_eur": 20.0,
                "title": "Game of Thrones Komplettbox Staffel 1-8 Blu-ray",
                "price": 15.0,
                "description": "Deutsche Komplettbox, alle 8 Staffeln komplett, top Zustand.",
                "platform": "willhaben",
                "location": "Wien",
            },
            {
                "id": "wl_trap_single",
                "wishlist_title": "Game of Thrones – Komplettbox (S1–S8)",
                "criteria": "4K UHD (≤ 55 €) oder Blu-ray (≤ 20 €), DE-Release, Komplettbox S1–S8",
                "limit_eur": 20.0,
                "title": "Game of Thrones Blu-ray Box Staffel 1 bis 5",
                "price": 15.0,
                "description": "Nur die ersten 5 Staffeln in der Box, Staffel 6-8 fehlen.",
                "platform": "willhaben",
                "location": "Graz",
            },
            {
                "id": "wl_trap_list",
                "wishlist_title": "Pokémon Platin-Edition (DS, CIB DE)",
                "criteria": "DS PAL DE, Original (KEINE Repro!), CIB",
                "limit_eur": 55.0,
                "title": "Nintendo DS Spiele Sammlung inkl. Pokemon Platin OVP",
                "price": 10.0,
                "description": "Mario Kart 10€, Nintendogs 5€, Pokemon Platin mit OVP 115€ Fixpreis.",
                "platform": "willhaben",
                "location": "Linz",
            },
        ]
        res = gk.verify_wishlist_matches(cands)
        for c in cands:
            v = res[c["id"]]
            tag = "CONFIRM" if v.confirmed else "REJECT "
            print(f"  [{tag}] {c['title'][:52]:<52} | {v.note}")


if __name__ == "__main__":
    main()
