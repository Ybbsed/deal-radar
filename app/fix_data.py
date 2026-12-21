from __future__ import annotations

import logging
from sqlalchemy import delete, select

from app.adapters.willhaben_adapter import AUSTRIAN_STATES
from app.config import configure_logging
from app.database import SessionLocal, init_db
from app.filters import is_pokemon_tech_listing, matches_profile_excludes
from app.models import Listing, PriceHistory, SearchProfile
from app.scoring import calculate_deal_score, refresh_db_medians, resolve_reference_price
from app.seed_profiles import BASE_PROFILES

logger = logging.getLogger(__name__)


def _chunked(seq: list, size: int = 500):
    for i in range(0, len(seq), size):
        yield seq[i : i + size]


def run_data_cleanup() -> None:
    """
    Schnelle Bulk-Bereinigung in Neon:
      1. Synchronisiert Profile (inkl. neuem aktivem 'Home-Server & Office Mini-PCs' Profil
         und pausiertem 'PC Hardware Schnapper', damit keine alten Mainboards/Downgrades mehr reinlaufen).
      2. Entfernt alte Bloated-Hardware-Eintraege im pausierten Tech-Profil (Status=active)
         sowie alle neuen Ausschluesse (z. B. Pokemon Kinderanzug, Handyreparatur-Werbung).
      3. Berechnet Mediane & Scores neu.
    """
    init_db()

    with SessionLocal() as db:
        existing_by_name = {
            p.name: p for p in db.scalars(select(SearchProfile).order_by(SearchProfile.id))
        }

        for item in BASE_PROFILES:
            for plat in item["platforms"]:
                full_name = f"{item['name']} ({plat.capitalize()})"
                prof = existing_by_name.get(full_name)
                if prof is None:
                    is_active = bool(item["is_active_override"]) if "is_active_override" in item else (plat != "vinted")
                    prof = SearchProfile(
                        name=full_name,
                        category=item["category"],
                        platform=plat,
                        keywords=item["keywords"],
                        exclude_keywords=list(item["exclude_keywords"]),
                        min_price=item.get("min_price"),
                        max_price=item["max_price"],
                        reference_source="db_median",
                        scan_interval_min=15,
                        is_active=is_active,
                        discord_webhook_env_key=item["discord_webhook_env_key"],
                        min_score_for_alert=70,
                    )
                    db.add(prof)
                    db.flush()
                    existing_by_name[full_name] = prof
                    logger.info("Neues Suchprofil angelegt: %s (aktiv=%s)", full_name, is_active)
                else:
                    prof.category = item["category"]
                    prof.keywords = item["keywords"]
                    prof.exclude_keywords = list(item["exclude_keywords"])
                    prof.min_price = item.get("min_price")
                    prof.max_price = item["max_price"]
                    prof.discord_webhook_env_key = item["discord_webhook_env_key"]
                    if "is_active_override" in item:
                        prof.is_active = bool(item["is_active_override"])
        db.commit()

        # Altes PC-Hardware-Bloat (active Inserate aus dem jetzt pausierten Tech-Profil) sauber leeren,
        # damit keine alten Asus-Boards / Handyreparaturen mehr den Feed blockieren
        old_tech = existing_by_name.get("PC Hardware Schnapper (Willhaben)")
        purged_tech = 0
        if old_tech and not old_tech.is_active:
            old_ids = list(
                db.scalars(
                    select(Listing.id).where(
                        Listing.profile_id == old_tech.id,
                        Listing.status == "active",
                    )
                )
            )
            for chunk in _chunked(old_ids, 500):
                db.execute(delete(PriceHistory).where(PriceHistory.listing_id.in_(chunk)))
                db.execute(delete(Listing).where(Listing.id.in_(chunk)))
            purged_tech = len(old_ids)
            if purged_tech:
                db.commit()
                logger.info("Alten PC-Hardware-Bloat geleert: %d Inserate entfernt (Profil pausiert bis Build-Specs feststehen).", purged_tech)

        # Pokemon-Tech Reklassifizierung
        pkmn_tech_wh = existing_by_name.get("Pokémon Spiele, Konsolen & Technik (Willhaben)")
        pkmn_gen_wh = existing_by_name.get("Pokémon Spiele & Misspells (Willhaben)")
        moved_to_pkmn_tech = 0
        if pkmn_tech_wh and pkmn_gen_wh:
            gen_listings = list(
                db.scalars(select(Listing).where(Listing.profile_id == pkmn_gen_wh.id))
            )
            move_updates = [
                {"id": item.id, "profile_id": pkmn_tech_wh.id}
                for item in gen_listings
                if is_pokemon_tech_listing(item.title, item.description_short)
            ]
            for chunk in _chunked(move_updates, 500):
                db.bulk_update_mappings(Listing, chunk)
            moved_to_pkmn_tech = len(move_updates)
            if moved_to_pkmn_tech:
                db.commit()

        profiles = list(db.scalars(select(SearchProfile).order_by(SearchProfile.id)))
        total_deleted = purged_tech
        total_updated = 0

        for profile in profiles:
            listings = list(db.scalars(select(Listing).where(Listing.profile_id == profile.id)))
            if not listings:
                continue

            delete_ids: list[int] = []
            keep_items: list[Listing] = []

            for item in listings:
                too_cheap = profile.min_price is not None and item.price < profile.min_price
                excluded = matches_profile_excludes(
                    item.title, item.description_short, profile.exclude_keywords
                )
                if item.status == "active" and (too_cheap or excluded):
                    delete_ids.append(item.id)
                else:
                    keep_items.append(item)

            if delete_ids:
                for chunk in _chunked(delete_ids, 500):
                    db.execute(delete(PriceHistory).where(PriceHistory.listing_id.in_(chunk)))
                    db.execute(delete(Listing).where(Listing.id.in_(chunk)))
                db.flush()
                total_deleted += len(delete_ids)

            refresh_db_medians(db, profile.id)
            ref_price, ref_source = resolve_reference_price(db, profile)

            update_rows: list[dict] = []
            for item in keep_items:
                new_cond = item.condition
                if new_cond and new_cond.strip().lower() in AUSTRIAN_STATES:
                    new_cond = None

                res = calculate_deal_score(
                    price=item.price,
                    title=item.title,
                    description_short=item.description_short,
                    condition=new_cond,
                    reference_price=ref_price,
                    reference_source=ref_source,
                    first_seen_at=item.first_seen_at,
                    is_new=False,
                )
                if item.deal_score != res.score or item.condition != new_cond:
                    update_rows.append(
                        {"id": item.id, "deal_score": res.score, "condition": new_cond}
                    )

            for chunk in _chunked(update_rows, 500):
                db.bulk_update_mappings(Listing, chunk)
            total_updated += len(update_rows)
            db.commit()

            logger.info(
                "Profil '%s' bereinigt | entfernt: %d | behalten: %d | aktualisiert: %d",
                profile.name,
                len(delete_ids),
                len(keep_items),
                len(update_rows),
            )

        logger.info(
            "FERTIG | Gesamt entfernt: %d | Aktualisiert: %d | Pokemon-Tech verschoben: %d",
            total_deleted,
            total_updated,
            moved_to_pkmn_tech,
        )


if __name__ == "__main__":
    configure_logging()
    run_data_cleanup()
