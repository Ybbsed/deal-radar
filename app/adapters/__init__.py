from __future__ import annotations

from app.adapters import auction_adapters as _auction_mod
from app.adapters.base import (
    BasePlatformAdapter,
    BaseReferenceAdapter,
    RawListing,
    ScanResult,
    compute_effective_price,
)
from app.adapters.geizhals_adapter import GeizhalsAdapter
from app.adapters.mock_adapter import MockAdapter
from app.adapters.vinted_adapter import VintedAdapter
from app.adapters.willhaben_adapter import WillhabenAdapter
from app.adapters.zenmarket_adapter import (
    JAPAN_CATEGORIES,
    JAPAN_PLATFORMS,
    ZenMarketAdapter,
    calculate_japan_landed_cost,
    detect_japan_system_and_region,
    get_jpy_per_eur_rate,
    parse_japan_listing_meta,
)


def _build_registry() -> dict[str, type[BasePlatformAdapter]]:
    reg: dict[str, type[BasePlatformAdapter]] = {
        "willhaben": WillhabenAdapter,
        "vinted": VintedAdapter,
        "mock": MockAdapter,
        "zenmarket": ZenMarketAdapter,
    }
    for obj in vars(_auction_mod).values():
        if isinstance(obj, type) and issubclass(obj, BasePlatformAdapter) and obj is not BasePlatformAdapter:
            pname = str(getattr(obj, "platform_name", "") or "").strip().lower()
            if pname and pname not in ("base", "auction_base"):
                reg[pname] = obj
    return reg


ADAPTER_REGISTRY: dict[str, type[BasePlatformAdapter]] = _build_registry()

AUCTION_PLATFORMS: set[str] = {
    "aurena",
    "karner_dechow",
    "dorotheum",
    "justiz_auktion",
    "zoll_auktion",
} | {
    k for k in ADAPTER_REGISTRY if k not in {"willhaben", "vinted", "mock", "zenmarket"}
}


def get_platform_adapter(platform: str) -> BasePlatformAdapter:
    key = (platform or "").strip().lower()
    cls = ADAPTER_REGISTRY.get(key)
    if cls is None:
        raise ValueError(f"Unbekannte Plattform: {platform!r}")
    return cls()


__all__ = [
    "AUCTION_PLATFORMS",
    "JAPAN_CATEGORIES",
    "JAPAN_PLATFORMS",
    "BasePlatformAdapter",
    "BaseReferenceAdapter",
    "RawListing",
    "ScanResult",
    "compute_effective_price",
    "calculate_japan_landed_cost",
    "detect_japan_system_and_region",
    "get_jpy_per_eur_rate",
    "parse_japan_listing_meta",
    "GeizhalsAdapter",
    "MockAdapter",
    "VintedAdapter",
    "WillhabenAdapter",
    "ZenMarketAdapter",
    "get_platform_adapter",
]