from app.adapters.auction_adapters import (
    AurenaAdapter,
    BaseAuctionAdapter,
    DorotheumAdapter,
    JustizAuktionAdapter,
    KarnerDechowAdapter,
    ZollAuktionAdapter,
)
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

AUCTION_PLATFORMS: set[str] = {
    "aurena",
    "karner_dechow",
    "dorotheum",
    "justiz_auktion",
    "zoll_auktion",
}

PLATFORM_ADAPTERS: dict[str, BasePlatformAdapter] = {
    "mock": MockAdapter(),
    "willhaben": WillhabenAdapter(),
    "vinted": VintedAdapter(),
    "aurena": AurenaAdapter(),
    "karner_dechow": KarnerDechowAdapter(),
    "dorotheum": DorotheumAdapter(),
    "justiz_auktion": JustizAuktionAdapter(),
    "zoll_auktion": ZollAuktionAdapter(),
}


def get_platform_adapter(platform: str) -> BasePlatformAdapter:
    key = (platform or "").lower().strip()
    if key not in PLATFORM_ADAPTERS:
        raise ValueError(f"Unbekannte Plattform: {platform!r}")
    return PLATFORM_ADAPTERS[key]


__all__ = [
    "BasePlatformAdapter",
    "BaseReferenceAdapter",
    "BaseAuctionAdapter",
    "RawListing",
    "ScanResult",
    "compute_effective_price",
    "MockAdapter",
    "WillhabenAdapter",
    "VintedAdapter",
    "AurenaAdapter",
    "KarnerDechowAdapter",
    "DorotheumAdapter",
    "JustizAuktionAdapter",
    "ZollAuktionAdapter",
    "GeizhalsAdapter",
    "AUCTION_PLATFORMS",
    "get_platform_adapter",
]
