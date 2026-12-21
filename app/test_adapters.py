from __future__ import annotations

import argparse
import re
import time
from types import SimpleNamespace

from app.adapters import get_platform_adapter
from app.adapters.auction_adapters import _http_get_resilient
from app.config import configure_logging

TESTS = [
    ("vinted", "pokemon", 5.0, 120.0),
    ("aurena", "", 1.0, 2000.0),
    ("karner_dechow", "", 1.0, 2000.0),
    ("dorotheum", "", 10.0, 2000.0),
    ("zoll_auktion", "thinkpad,esprimo,laptop,bosch", 1.0, 2000.0),
    ("justiz_auktion", "", 1.0, 2000.0),
]


def main() -> None:
    configure_logging()
    parser = argparse.ArgumentParser(description="Live-Test fuer Vinted & alle 5 Auktions-Adapter")
    parser.add_argument("--debug", action="store_true", help="Zeigt zusaetzliche Diagnose bei 0 Treffern")
    args = parser.parse_args()

    print("=" * 92)
    print(f"{'PLATTFORM':<16} | {'STATUS':<8} | {'TREFFER':>7} | {'DAUER':>7} | BEISPIEL / HINWEIS")
    print("-" * 92)
    for plat, kw, min_p, max_p in TESTS:
        adapter = get_platform_adapter(plat)
        dummy_profile = SimpleNamespace(
            id=0,
            name=f"Diagnose {plat}",
            platform=plat,
            category="auctions" if plat != "vinted" else "pokemon",
            keywords=kw or None,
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
            sample = f"{first.title[:38]} @ {first.price:.2f}€{eff_txt}"
        else:
            sample = res.error_message or "0 Treffer"

        print(f"{plat:<16} | {res.status:<8} | {len(res.listings):>7} | {ms:>5}ms | {sample}")

        if args.debug and not res.listings and plat == "aurena":
            try:
                sc, body, fu = _http_get_resilient("https://www.aurena.at/auktionen", timeout_sec=20.0)
                script_tags = re.findall(r"<script[^>]{0,120}>", body)[:8]
                posten_links = sorted(set(re.findall(r'/posten/\d+[^"\x27\s<]{0,40}', body)))[:4]
                auktion_links = sorted(set(re.findall(r'/auktion/\d+[^"\x27\s<]{0,40}', body)))[:4]
                print(f"   [DEBUG AURENA] HTTP {sc} len={len(body)} | scripts={script_tags[:4]}")
                print(f"   [DEBUG AURENA] posten={posten_links} | auktion={auktion_links}")
            except Exception as exc:
                print(f"   [DEBUG AURENA] Fehler: {exc}")
    print("=" * 92)


if __name__ == "__main__":
    main()
