from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from app.models import SearchProfile


@dataclass
class RawListing:
    platform: str
    external_id: str
    title: str
    price: float
    url: str
    currency: str = "EUR"
    description_short: str | None = None
    location: str | None = None
    condition: str | None = None
    shipping_available: bool = False
    image_url: str | None = None


@dataclass
class ScanResult:
    listings: list[RawListing] = field(default_factory=list)
    # Nur wenn is_complete=True und status=="ok" darf der Sold-Tracker missed_scans hochzaehlen!
    is_complete: bool = True
    status: str = "ok"  # ok | blocked | error
    error_message: str | None = None


class BasePlatformAdapter(ABC):
    platform_name: str = "base"

    @abstractmethod
    def fetch_listings(
        self,
        profile: "SearchProfile",
        *,
        is_baseline: bool = False,
        scan_tick: int = 0,
    ) -> ScanResult:
        """Stufe 1: Ruft Inserate aus der Listenansicht ab."""
        raise NotImplementedError

    def fetch_detail(self, listing: RawListing) -> RawListing:
        """Stufe 2 (Detail-Cache): Optionaler Detail-Abruf nur fuer neue/geaenderte Inserate."""
        return listing


class BaseReferenceAdapter(ABC):
    source_name: str = "reference"

    @abstractmethod
    def fetch_reference_price(self, url: str) -> float | None:
        """Laedt einen externen Neupreis-Referenzwert (z. B. Geizhals.at)."""
        raise NotImplementedError
