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
    Schnelle Bulk-Bereinigung der Neon-Datenbank (dauert nur wenige Sekunden):
      1. Aktualisiert alle Suchprofile (saubere Keywords, Excludes, min_price) und legt
         falls noetig das neue Profil 'Pokémon Spiele, Konsolen & Technik' an.
      2. Verschiebt passende bestehende Pokemon-Spiele/Konsolen/Technik-Inserate direkt
         in das neue Profil, damit der neue Tab sofort gefuellt ist.
      3. Entfernt per Bulk-DELETE alle unerwuenschten Treffer (Tauschen, Briefmarken,
         Sondermuenzen, Schmuck, Pokemon-Kleidung, Lockpreise unter min_price).
      4. Entfernt Bundeslaender aus condition & berechnet Mediane + Scores per Bulk-UPDATE neu.
    """
    init_db()

    with SessionLocal() as db:
        existing_by_name = {
            p.name: p for p in db.scalars(select(SearchProfile).order_by(SearchProfile.id))
        }

        # 1) Profile synchronisieren (aktualisieren oder fehlende neu anlegen)
        for item in BASE_PROFILES:
            for plat in item["platforms"]:
                full_name = f"{item['name']} ({plat.capitalize()})"
                prof = existing_by_name.get(full_name)
                if prof is None:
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
                        is_active=(plat != "vinted"),
                        discord_webhook_env_key=item["discord_webhook_env_key"],
                        min_score_for_alert=70,
                    )
                    db.add(prof)
                    db.flush()
                    existing_by_name[full_name] = prof
                    logger.info("Neues Suchprofil angelegt: %s", full_name)
                else:
                    prof.category = item["category"]
                    prof.keywords = item["keywords"]
                    prof.exclude_keywords = list(item["exclude_keywords"])
                    prof.min_price = item.get("min_price")
                    prof.max_price = item["max_price"]
                    prof.discord_webhook_env_key = item["discord_webhook_env_key"]
        db.commit()

        # 2) Bestehende Pokemon-Spiele/Konsolen/Technik in das neue Profil umhaengen
        pkmn_tech_wh = existing_by_name.get("Pokémon Spiele, Konsolen & Technik (Willhaben)")
        pkmn_gen_wh = existing_by_name.get("Pokémon Spiele & Misspells (Willhaben)")
        moved_to_pkmn_tech = 0
        if pkmn_tech_wh and pkmn_gen_wh:
            gen_listings = list(
                db.scalars(select(Listing).where(Listing.profile_id == pkmn_gen_wh.id))
            )
            move_updates = []
            for item in gen_listings:
                if is_pokemon_tech_listing(item.title, item.description_short):
                    move_updates.append({"id": item.id, "profile_id": pkmn_tech_wh.id})
            for chunk in _chunked(move_updates, 500):
                db.bulk_update_mappings(Listing, chunk)
            moved_to_pkmn_tech = len(move_updates)
            if moved_to_pkmn_tech:
                db.commit()
                logger.info("Pokemon-Reklassifizierung: %d Spiele/Konsolen/Technik-Inserate in den neuen Tab verschoben.", moved_to_pkmn_tech)

        # 3) Pro Profil per Bulk-DELETE filtern und per Bulk-UPDATE neu bewerten
        profiles = list(db.scalars(select(SearchProfile).order_by(SearchProfile.id)))
        total_deleted = 0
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
            "FERTIG | Gesamt entfernt: %d | Neu bewertet/gefixt: %d | In Pokemon-Tech verschoben: %d",
            total_deleted,
            total_updated,
            moved_to_pkmn_tech,
        )


if __name__ == "__main__":
    configure_logging()
    run_data_cleanup()
