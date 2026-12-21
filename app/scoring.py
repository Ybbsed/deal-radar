from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from statistics import median

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import Listing, ReferencePrice, SearchProfile, utcnow

# Keyword-Malus (Abzug in Punkten fuer wertmindernde Hinweise im Titel/Beschreibung)
KEYWORD_PENALTIES: dict[str, int] = {
    "ohne ovp": 8,
    "gebrauchsspuren": 6,
    "kratzer": 8,
    "leicht defekt": 20,
    "bastler": 25,
    "fehlt": 10,
    "ohne kabel": 6,
    "ohne ladegeraet": 6,
    "ohne ladegerät": 6,
    "ohne controller": 10,
}

# Lockpreis- / Einzelpreis-Hinweise (typische 1-2 EUR Willhaben-Platzhalter bei Sammlungsaufloesungen)
PLACEHOLDER_HINTS: tuple[str, ...] = (
    "pro stück",
    "pro stueck",
    "je stück",
    "je stueck",
    "preis pro",
    "ab 1€",
    "ab 1 €",
    "ab 2€",
    "ab 2 €",
    "symbolpreis",
    "preis auf anfrage",
    "macht mir angebote",
    "macht angebote",
    "preisliste",
    "einzelverkauf",
)

# Positive Signale fuer Sammler/Neuware
KEYWORD_BONUSES: dict[str, int] = {
    "sealed": 5,
    "neu / ovp": 4,
    "inkl. rechnung": 4,
    "garantie": 4,
    "mint": 3,
    "neuwertig": 2,
}


@dataclass
class ScoreResult:
    score: int
    reference_price: float | None
    reference_source: str | None
    savings_pct: float | None


def refresh_db_medians(db: Session, profile_id: int) -> None:
    """
    Berechnet und speichert `db_median_active` und `db_median_sold` in `reference_prices`.
    Ignoriert offensichtliche 1-2 EUR Lockpreise fuer einen saubereren Markt-Median,
    sofern genuegend regulaere Inserate vorhanden sind.
    """
    active_raw = list(
        db.scalars(
            select(Listing.price).where(
                Listing.profile_id == profile_id,
                Listing.status.in_(["active", "saved"]),
                Listing.price > 0,
            )
        )
    )
    sold_raw = list(
        db.scalars(
            select(Listing.price).where(
                Listing.profile_id == profile_id,
                Listing.status == "removed_or_sold",
                Listing.price > 0,
            )
        )
    )

    def _clean_prices(vals: list[float]) -> list[float]:
        non_bait = [v for v in vals if v > 2.0]
        return non_bait if len(non_bait) >= 5 else vals

    active_prices = _clean_prices(active_raw)
    sold_prices = _clean_prices(sold_raw)

    now = utcnow()
    for source, values in (
        ("db_median_active", active_prices),
        ("db_median_sold", sold_prices),
    ):
        if not values:
            continue
        med = round(float(median(values)), 2)
        existing = db.scalar(
            select(ReferencePrice).where(
                ReferencePrice.profile_id == profile_id,
                ReferencePrice.source == source,
            )
        )
        if existing:
            existing.reference_price = med
            existing.sample_size = len(values)
            existing.updated_at = now
        else:
            db.add(
                ReferencePrice(
                    profile_id=profile_id,
                    source=source,
                    reference_price=med,
                    sample_size=len(values),
                    updated_at=now,
                )
            )
    db.flush()


def resolve_reference_price(db: Session, profile: SearchProfile) -> tuple[float | None, str | None]:
    """
    Ermittelt die Vergleichsbasis nach definierter Prioritaet:
      1. target_price (falls im Profil gesetzt)
      2. gecachter geizhals-Preis (aus reference_prices)
      3. db_median_sold -> db_median_active (aus reference_prices)
    """
    refs = {
        rp.source: rp.reference_price
        for rp in db.scalars(select(ReferencePrice).where(ReferencePrice.profile_id == profile.id))
    }

    pref = (profile.reference_source or "db_median").lower()
    if pref == "geizhals":
        candidates = [
            ("geizhals", refs.get("geizhals")),
            ("target_price", profile.target_price),
            ("db_median_sold", refs.get("db_median_sold")),
            ("db_median_active", refs.get("db_median_active")),
        ]
    else:
        candidates = [
            ("target_price", profile.target_price),
            ("geizhals", refs.get("geizhals")),
            ("db_median_sold", refs.get("db_median_sold")),
            ("db_median_active", refs.get("db_median_active")),
        ]

    for source_name, value in candidates:
        if value is not None and value > 0:
            return float(value), source_name

    return None, None


def calculate_deal_score(
    *,
    price: float,
    title: str,
    description_short: str | None,
    condition: str | None,
    reference_price: float | None,
    reference_source: str | None,
    first_seen_at: datetime | None = None,
    is_new: bool = False,
) -> ScoreResult:
    """
    Kalibrierter Deal-Score (0 bis 100 Punkte):
      - Basis 50 bei Preis == Referenzpreis
      - Ausgewogene Steigung: +0.50 Punkte pro % Ersparnis
        -> ~30 % unter Referenz + frisch => 70 Punkte (Alert-Schwelle)
        -> ~50 % unter Referenz + frisch => 80 Punkte (Top-Deal)
        -> ~85-90 % unter Referenz       => 95-100 Punkte (echter Ausreisser)
      - Lockpreis-Schutz:
        -> <= 2 EUR bei Referenz >= 15 EUR wird hart auf max. 30 gedeckelt (kein Discord-Spam)
        -> Platzhalter-Texte ("pro Stueck", "Preisliste", "ab 1 €") werden auf max. 55 gedeckelt
      - Frische-Bonus: +5 Punkte (<= 15 Min), +2 Punkte (<= 60 Min)
    """
    score = 50.0
    savings_pct: float | None = None

    if reference_price and reference_price > 0 and price >= 0:
        savings_pct = round(((reference_price - price) / reference_price) * 100.0, 1)
        score = 50.0 + (savings_pct * 0.50)

    # Frische-Bonus
    if is_new:
        score += 5.0
    elif first_seen_at is not None:
        now = datetime.now(timezone.utc)
        fs = first_seen_at if first_seen_at.tzinfo else first_seen_at.replace(tzinfo=timezone.utc)
        age_min = (now - fs).total_seconds() / 60.0
        if age_min <= 15:
            score += 5.0
        elif age_min <= 60:
            score += 2.0

    haystack = " ".join(filter(None, [title, description_short, condition])).lower()

    # Keyword-Malus & Bonus
    for kw, penalty in KEYWORD_PENALTIES.items():
        if kw in haystack:
            score -= penalty
    for kw, bonus in KEYWORD_BONUSES.items():
        if kw in haystack:
            score += bonus

    # Lockpreis- / Platzhalter-Schutz (harte Deckelung gegen 1-2 EUR Sammlungs-Lockpreise)
    if reference_price and reference_price >= 15.0 and price <= 2.0:
        score = min(score - 45.0, 30.0)
    elif any(hint in haystack for hint in PLACEHOLDER_HINTS):
        score = min(score - 30.0, 55.0)

    clamped = max(0, min(100, int(round(score))))
    return ScoreResult(
        score=clamped,
        reference_price=reference_price,
        reference_source=reference_source,
        savings_pct=savings_pct,
    )
