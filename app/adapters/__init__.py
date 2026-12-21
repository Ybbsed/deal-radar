from app.adapters.base import BasePlatformAdapter, BaseReferenceAdapter, RawListing, ScanResult
from app.adapters.geizhals_adapter import GeizhalsAdapter
from app.adapters.mock_adapter import MockAdapter
from app.adapters.vinted_adapter import VintedAdapter
from app.adapters.willhaben_adapter import WillhabenAdapter

PLATFORM_ADAPTERS: dict[str, BasePlatformAdapter] = {
    "mock": MockAdapter(),
    "willhaben": WillhabenAdapter(),
    "vinted": VintedAdapter(),
}


def get_platform_adapter(platform: str) -> BasePlatformAdapter:
    key = (platform or "").lower().strip()
    if key not in PLATFORM_ADAPTERS:
        raise ValueError(f"Unbekannte Plattform: {platform!r}")
    return PLATFORM_ADAPTERS[key]


__all__ = [
    "BasePlatformAdapter",
    "BaseReferenceAdapter",
    "RawListing",
    "ScanResult",
    "MockAdapter",
    "WillhabenAdapter",
    "VintedAdapter",
    "GeizhalsAdapter",
    "get_platform_adapter",
]
