from __future__ import annotations

import logging
from sqlalchemy import select

from app.adapters.willhaben_adapter import AUSTRIAN_STATES
from app.config import configure_logging
from app.database import SessionLocal, init_db
from app.models import Listing, SearchProfile
from app.scoring import calculate_deal_score, refresh_db_medians, resolve_reference_price
from app.seed_profiles import BASE_PROFILES

logger = logging.getLogger(__name__)


def run_data_cleanup() -> None:
    """
    Bereinigt deine bereits gespeicherten Neon-Daten in wenigen Sekunden (ohne Re-Scrape):
      1. Aktualisiert min_price & verfeinerte Keywords/Excludes auf den bestehenden Suchprofilen.
      2. Entfernt faelschlich als `condition` gespeicherte Bundeslaender (Wien, Tirol, ...).
      3. Entfernt offensichtliche Lockpreis-/Beifang-Inserate unterhalb des neuen min_price.
      4. Berechnet alle DB-Mediane (`reference_prices`) und Deal-Scores neu.
    """
    init_db()

    # Lookup-Map: Profilname -> Zielkonfiguration
    target_cfg: dict[str, dict] = {}
    for item in BASE_PROFILES:
        for plat in item["platforms"]:
            full_name = f"{item['name']} ({plat.capitalize()})"
            target_cfg[full_name] = item

    with SessionLocal() as db:
        profiles = list(db.scalars(select(SearchProfile).order_by(SearchProfile.id)))
        updated_profiles = 0
        removed_below_min = 0
        fixed_conditions = 0
        rescored_listings = 0

        for profile in profiles:
            cfg = target_cfg.get(profile.name)
            if cfg:
                profile.min_price = cfg.get("min_price")
                profile.keywords = cfg["keywords"]
                profile.exclude_keywords = list(cfg["exclude_keywords"])
                updated_profiles += 1

            listings = list(db.scalars(select(Listing).where(Listing.profile_id == profile.id)))
            for item in listings:
                # 1) Bundesland aus condition entfernen
                if item.condition and item.condition.strip().lower() in AUSTRIAN_STATES:
                    item.condition = None
                    fixed_conditions += 1

                # 2) Lockpreise unter min_price (oder neue exclude_keywords wie 'dvd' bei Blu-ray) entfernen
                too_cheap = profile.min_price is not None and item.price < profile.min_price
                haystack = f"{item.title} {item.description_short or ''}".lower()
                excluded = any(str(kw).lower() in haystack for kw in (profile.exclude_keywords or []))
                if item.status == "active" and (too_cheap or excluded):
                    db.delete(item)
                    removed_below_min += 1

            db.flush()
            refresh_db_medians(db, profile.id)
            ref_price, ref_source = resolve_reference_price(db, profile)

            # 3) Alle verbleibenden Inserate mit der neuen kalibrierten Formel neu bewerten
            remaining = list(db.scalars(select(Listing).where(Listing.profile_id == profile.id)))
            for item in remaining:
                res = calculate_deal_score(
                    price=item.price,
                    title=item.title,
                    description_short=item.description_short,
                    condition=item.condition,
                    reference_price=ref_price,
                    reference_source=ref_source,
                    first_seen_at=item.first_seen_at,
                    is_new=False,
                )
                item.deal_score = res.score
                rescored_listings += 1

        db.commit()
        logger.info(
            "Daten-Bereinigung abgeschlossen | Profile aktualisiert: %d | Bundesland-Condition gefixt: %d | "
            "Lockpreise/Beifang entfernt: %d | Inserate neu bewertet: %d",
            updated_profiles,
            fixed_conditions,
            removed_below_min,
            rescored_listings,
        )


if __name__ == "__main__":
    configure_logging()
    run_data_cleanup()
