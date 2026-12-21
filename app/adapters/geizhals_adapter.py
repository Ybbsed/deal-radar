from __future__ import annotations

import logging

from app.adapters.base import BaseReferenceAdapter

logger = logging.getLogger(__name__)


class GeizhalsAdapter(BaseReferenceAdapter):
    """
    Referenzpreis-Adapter (Stub) fuer Neupreis-Vergleiche ueber Geizhals.at.

    Erweiterungspunkt:
    - Ruft die hinterlegte `geizhals_url` (z. B. https://geizhals.at/...) ab,
      parst den niedrigsten AT-Haendlerpreis (JSON-LD `offers.lowPrice` oder Preis-Span)
      und speichert ihn ueber den Worker in `reference_prices` (source='geizhals').
    """

    source_name = "geizhals"

    def fetch_reference_price(self, url: str) -> float | None:
        if not url:
            return None
        logger.debug("GeizhalsAdapter Stub: noch kein Live-Fetch fuer %s aktiviert.", url)
        return None
