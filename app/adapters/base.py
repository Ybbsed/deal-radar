from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from datetime import datetime
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from app.models import SearchProfile


def compute_effective_price(
    bid_price: float,
    buyer_premium_pct: float | None = None,
    vat_pct: float | None = None,
) -> float:
    """
    Berechnet den realen Endpreis bei Insolvenz-/Liquidierungsauktionen:
      Endpreis = Gebot * (1 + Aufgeld%) * (1 + USt%)
    Beispiel Aurena (18% Aufgeld + 20% USt auf Gebot & Aufgeld): 100 EUR -> 141.60 EUR.
    Beispiel Justiz/Zoll (0% / 0%): 100 EUR -> 100.00 EUR.
    """
    prem = max(0.0, float(buyer_premium_pct or 0.0))
    vat = max(0.0, float(vat_pct or 0.0))
    return round(float(bid_price) * (1.0 + prem / 100.0) * (1.0 + vat / 100.0), 2)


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
    # Auktions- & Liquidierungsfelder
    is_auction: bool = False
    ends_at: datetime | None = None
    bid_count: int | None = None
    buyer_premium_pct: float | None = None
    vat_pct: float | None = None
    effective_price: float | None = None


@dataclass
class ScanResult:
    listings: list[RawListing] = field(default_factory=list)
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
