from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from statistics import median

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import Listing, ReferencePrice, SearchProfile, utcnow

# Keyword-Malus (Abzug in Punkten fuer wertmindernde Hinweise im Titel/Beschreibung)
KEYWORD_PENALTIES: dict[str, int] = {
    "ohne ovp": 10,
    "gebrauchsspuren": 8,
    "kratzer": 10,
    "leicht defekt": 20,
    "bastler": 25,
    "fehlt": 12,
    "ohne kabel": 8,
    "ohne ladegeraet": 8,
    "ohne ladegerät": 8,
    "ohne controller": 12,
}

# Positive Signale fuer Sammler/Neuware
KEYWORD_BONUSES: dict[str, int] = {
    "sealed": 5,
    "neu / ovp": 4,
    "inkl. rechnung": 4,
    "garantie": 4,
    "mint": 3,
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
    Bleibt auch erhalten, wenn alte Inserate spaeter archiviert und geloescht werden.
    """
    active_prices = list(
        db.scalars(
            select(Listing.price).where(
                Listing.profile_id == profile_id,
                Listing.status.in_(["active", "saved"]),
                Listing.price > 0,
            )
        )
    )
    sold_prices = list(
        db.scalars(
            select(Listing.price).where(
                Listing.profile_id == profile_id,
                Listing.status == "removed_or_sold",
                Listing.price > 0,
            )
        )
    )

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

    # Prioritaetskette aufbauen (bevorzugte Quelle nach vorne, danach Fallback)
    candidates: list[tuple[str, float | None]] = []
    pref = (profile.reference_source or "db_median").lower()

    if pref == "target_price":
        candidates = [
            ("target_price", profile.target_price),
            ("geizhals", refs.get("geizhals")),
            ("db_median_sold", refs.get("db_median_sold")),
            ("db_median_active", refs.get("db_median_active")),
        ]
    elif pref == "geizhals":
        candidates = [
            ("geizhals", refs.get("geizhals")),
            ("target_price", profile.target_price),
            ("db_median_sold", refs.get("db_median_sold")),
            ("db_median_active", refs.get("db_median_active")),
        ]
    else:
        # Standard laut Spec: target_price -> geizhals -> db_median (sold/active)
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
    Berechnet einen Deal-Score von 0 bis 100 Punkten:
      - Basis-Score 50 bei Preis == Referenzpreis
      - Prozentuale Ersparnis: +1.15 Punkte pro % unter Referenz (bzw. Abzug darueber)
      - Frische-Bonus: +8 Punkte fuer brandneue Inserate (<= 15 Min alt)
      - Keyword-Malus / -Bonus fuer Zustandshinweise
    """
    score = 50.0
    savings_pct: float | None = None

    if reference_price and reference_price > 0 and price >= 0:
        savings_pct = round(((reference_price - price) / reference_price) * 100.0, 1)
        score = 50.0 + (savings_pct * 1.15)

    # Frische-Bonus
    if is_new:
        score += 8.0
    elif first_seen_at is not None:
        now = datetime.now(timezone.utc)
        fs = first_seen_at if first_seen_at.tzinfo else first_seen_at.replace(tzinfo=timezone.utc)
        age_min = (now - fs).total_seconds() / 60.0
        if age_min <= 15:
            score += 8.0
        elif age_min <= 60:
            score += 4.0

    # Keyword-Malus & Bonus
    haystack = " ".join(filter(None, [title, description_short, condition])).lower()
    for kw, penalty in KEYWORD_PENALTIES.items():
        if kw in haystack:
            score -= penalty
    for kw, bonus in KEYWORD_BONUSES.items():
        if kw in haystack:
            score += bonus

    clamped = max(0, min(100, int(round(score))))
    return ScoreResult(
        score=clamped,
        reference_price=reference_price,
        reference_source=reference_source,
        savings_pct=savings_pct,
    )
