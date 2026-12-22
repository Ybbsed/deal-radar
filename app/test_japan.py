from __future__ import annotations

from types import SimpleNamespace

from app.adapters.zenmarket_adapter import (
    ZenMarketAdapter,
    calculate_japan_landed_cost,
    get_jpy_per_eur_rate,
    parse_japan_listing_meta,
)
from app.ai_filter import AIGatekeeper
from app.config import configure_logging
from app.filters import matches_profile_relevance


def main() -> None:
    configure_logging()
    rate = get_jpy_per_eur_rate()
    print(f"=== 1) Live EUR/JPY Wechselkurs: 1 EUR = {rate:.2f} JPY ===\n")

    print("=== 2) ZenMarket Live-Scan (Yahoo! Auctions + Mercari + Yahoo Flea) ===")
    adapter = ZenMarketAdapter(page_size=15, max_keywords_per_run=2)
    dummy_profile = SimpleNamespace(
        id=999,
        name="JP Consoles Test",
        category="japan_consoles",
        platform="zenmarket",
        keywords="New 3DS LL 本体,クラブニンテンドー ゲームキューブ",
        min_price=20.0,
        max_price=240.0,
    )
    res = adapter.fetch_listings(dummy_profile, is_baseline=True)
    clean = [
        x for x in res.listings
        if matches_profile_relevance("JP Consoles Test", "japan_consoles", x.title, x.description_short)
        or matches_profile_relevance("Club Nintendo", "japan_club_nintendo", x.title, x.description_short)
    ]
    print(f"Status: {res.status} | Roh-Treffer: {len(res.listings)} | Nach Junk-/Batterie-Filter: {len(clean)}")
    for item in clean[:6]:
        meta = parse_japan_listing_meta(item)
        c = meta["cost"]
        print(
            f"  - [{meta['marketplace']:<15}] {meta['system']:<13} | "
            f"JP ¥{c.price_jpy:>6,} ({c.price_eur:>5.0f}€) | 5er-Paket AT: ~{c.bundle_total_eur:>3.0f}€ | Einzeln: ~{c.single_total_eur:>3.0f}€"
        )
        print(f"    Titel: {item.title[:80]}")
        print(f"    Link : {item.url}")

    gk = AIGatekeeper()
    if gk.is_active:
        print("\n=== 3) Gemini Japan-Uebersetzer + Fallen- & SUPER-HOT-Test ===")
        c_hot = calculate_japan_landed_cost(price_jpy=14000, jpy_rate=rate, free_jp_shipping=True)
        c_norm = calculate_japan_landed_cost(price_jpy=26000, jpy_rate=rate, free_jp_shipping=False)
        c_junk = calculate_japan_landed_cost(price_jpy=6000, jpy_rate=rate, free_jp_shipping=False)
        c_over = calculate_japan_landed_cost(price_jpy=498000, jpy_rate=rate, free_jp_shipping=True)
        sample_candidates = [
            {
                "id": "jp_hot",
                "platform": "zenmarket",
                "title": "美品 Newニンテンドー3DS LL ゼルダの伝説 ムジュラの仮面 3D パック 完品 動作確認済",
                "price": c_hot.price_eur,
                "effective_price": c_hot.bundle_total_eur,
                "score": 96,
                "location": "Mercari JP · ¥14,000 · Free JP",
                "description": "箱・説明書完備、液晶黄ばみなし、極美品。",
                "is_japan": True,
            },
            {
                "id": "jp_normal",
                "platform": "zenmarket",
                "title": "[美品]New Nintendo 3DSLL メタリックブラック 動作確認済み",
                "price": c_norm.price_eur,
                "effective_price": c_norm.bundle_total_eur,
                "score": 76,
                "location": "Mercari JP · ¥26,000",
                "description": "目立った傷や汚れなし、本体のみ。",
                "is_japan": True,
            },
            {
                "id": "jp_yellow_screen",
                "platform": "zenmarket",
                "title": "Newニンテンドー3DS LL 本体 下画面液晶黄ばみ大 ヒンジ緩み",
                "price": c_junk.price_eur,
                "effective_price": c_junk.bundle_total_eur,
                "score": 88,
                "location": "Yahoo! Auctions · ¥6,000",
                "description": "画面黄ばみが強く、ヒンジにひびあり。",
                "is_japan": True,
            },
            {
                "id": "jp_overpriced",
                "platform": "zenmarket",
                "title": "Nintendo newニンテンドー2DSLL ハイリア ゼルダの伝説 極美品",
                "price": c_over.price_eur,
                "effective_price": c_over.bundle_total_eur,
                "score": 70,
                "location": "Yahoo Flea · ¥498,000 · Free JP",
                "description": "目立った傷や汚れなし",
                "is_japan": True,
            },
        ]
        out = gk.evaluate_batch(
            profile_name="JP Exclusives Test",
            category="japan_exclusives",
            candidates=sample_candidates,
        )
        for cand in sample_candidates:
            d = out[cand["id"]]
            tag = "REJECT   " if not d.keep else ("SUPER-HOT" if d.super_hot else "KEEP     ")
            print(f"  [{tag}] {cand['location']:<28} (5er AT: ~{cand['effective_price']:.0f}€)")
            print(f"    DE   : {d.translated_title or '-'}")
            print(f"    Grund: {d.reason}" + (f" | PITCH: {d.super_hot_pitch}" if d.super_hot_pitch else ""))


if __name__ == "__main__":
    main()
