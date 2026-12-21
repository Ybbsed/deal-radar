from __future__ import annotations

import time
from types import SimpleNamespace

from app.adapters import get_platform_adapter
from app.config import configure_logging

TESTS = [
    ("vinted", "pokemon", 5.0, 120.0),
    ("aurena", "laptop", 10.0, 600.0),
    ("karner_dechow", "laptop", 10.0, 600.0),
    ("dorotheum", "kamera", 20.0, 600.0),
    ("justiz_auktion", "laptop", 10.0, 500.0),
    ("zoll_auktion", "thinkpad", 10.0, 500.0),
]


def main() -> None:
    configure_logging()
    print("=" * 78)
    print(f"{'PLATTFORM':<16} | {'STATUS':<8} | {'TREFFER':>7} | {'DAUER':>7} | BEISPIEL / HINWEIS")
    print("-" * 78)
    for plat, kw, min_p, max_p in TESTS:
        adapter = get_platform_adapter(plat)
        dummy_profile = SimpleNamespace(
            id=0,
            name=f"Diagnose {plat}",
            platform=plat,
            category="auctions" if plat != "vinted" else "pokemon",
            keywords=kw,
            query_url=None,
            min_price=min_p,
            max_price=max_p,
            exclude_keywords=[],
        )
        t0 = time.perf_counter()
        res = adapter.fetch_listings(dummy_profile, is_baseline=False, scan_tick=0)
        ms = int((time.perf_counter() - t0) * 1000)

        if res.listings:
            first = res.listings[0]
            eff_txt = f" (eff. {first.effective_price:.2f}€)" if first.effective_price else ""
            sample = f"{first.title[:34]} @ {first.price:.2f}€{eff_txt}"
        else:
            sample = res.error_message or "0 Treffer (evtl. JS-Rendering oder andere Such-URL)"

        print(f"{plat:<16} | {res.status:<8} | {len(res.listings):>7} | {ms:>5}ms | {sample}")
    print("=" * 78)


if __name__ == "__main__":
    main()
