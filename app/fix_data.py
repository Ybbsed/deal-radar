from __future__ import annotations

import logging
from sqlalchemy import delete, select

from app.adapters.willhaben_adapter import AUSTRIAN_STATES
from app.config import configure_logging, get_settings
from app.database import SessionLocal, init_db
from app.filters import (
    classify_vinted_origin,
    is_pokemon_tech_listing,
    matches_profile_excludes,
    matches_profile_relevance,
)
from app.models import Listing, PriceHistory, SearchProfile
from app.scoring import calculate_deal_score, refresh_db_medians, resolve_reference_price
from app.seed_profiles import BASE_PROFILES

logger = logging.getLogger(__name__)


def _chunked(seq: list, size: int = 500):
    for i in range(0, len(seq), size):
        yield seq[i : i + size]


def run_data_cleanup(activate_vinted: bool = True) -> None:
    """
    Idempotentes Upgrade & Cleanup auf Neon:
      1. Synchronisiert Suchprofile (inkl. neuer FR/IT-Card-Excludes).
      2. Entfernt sofort bestehende Auslands-Vinted-Altlasten (FR/IT/ES/NL/PL/unklar) aus dem aktiven Feed
         und markiert echte AT/DACH-Vinted-Inserate sauber im Standort.
      3. Bereinigt alle Inserate gegen aktuelle Excludes & Relevanz-Filter.
    """
    init_db()
    allowed_countries = get_settings().vinted_allowed_countries

    with SessionLocal() as db:
        existing_by_name = {
            p.name: p for p in db.scalars(select(SearchProfile).order_by(SearchProfile.id))
        }

        for item in BASE_PROFILES:
            for plat in item["platforms"]:
                full_name = f"{item['name']} ({plat.capitalize()})"
                prof = existing_by_name.get(full_name)
                if "is_active_override" in item:
                    is_active = bool(item["is_active_override"])
                elif plat == "vinted":
                    is_active = activate_vinted
                else:
                    is_active = True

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
                        scan_interval_min=int(item.get("scan_interval_min", 15)),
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
                    prof.scan_interval_min = int(item.get("scan_interval_min", prof.scan_interval_min or 15))
                    prof.discord_webhook_env_key = item["discord_webhook_env_key"]
                    if plat == "vinted" and activate_vinted:
                        prof.is_active = True
                    elif "is_active_override" in item:
                        prof.is_active = is_active
        db.commit()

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
        total_deleted = 0
        total_vinted_foreign_removed = 0
        total_updated = 0

        for profile in profiles:
            listings = list(db.scalars(select(Listing).where(Listing.profile_id == profile.id)))
            if not listings:
                continue

            delete_ids: list[int] = []
            keep_items: list[tuple[Listing, str | None]] = []

            for item in listings:
                cmp_price = item.effective_price if (item.is_auction and item.effective_price is not None) else item.price
                too_cheap = profile.min_price is not None and cmp_price < profile.min_price
                excluded = matches_profile_excludes(
                    item.title, item.description_short, profile.exclude_keywords
                )
                irrelevant = not matches_profile_relevance(
                    profile.name, profile.category, item.title, item.description_short
                )

                new_loc = item.location
                foreign_vinted_bloat = False
                if item.platform == "vinted" and item.status == "active":
                    # Bereits von Gemini als KI-Tipp markierte Auslands-Deals behalten
                    if "KI-Tipp" not in (item.location or ""):
                        loc_label, _, is_foreign, _ = classify_vinted_origin(
                            title=item.title,
                            description_short=item.description_short,
                            allowed_countries=allowed_countries,
                        )
                        if is_foreign:
                            foreign_vinted_bloat = True
                        else:
                            new_loc = loc_label

                if item.status == "active" and (too_cheap or excluded or irrelevant or foreign_vinted_bloat):
                    delete_ids.append(item.id)
                    if foreign_vinted_bloat:
                        total_vinted_foreign_removed += 1
                else:
                    keep_items.append((item, new_loc))

            if delete_ids:
                for chunk in _chunked(delete_ids, 500):
                    db.execute(delete(PriceHistory).where(PriceHistory.listing_id.in_(chunk)))
                    db.execute(delete(Listing).where(Listing.id.in_(chunk)))
                db.flush()
                total_deleted += len(delete_ids)

            refresh_db_medians(db, profile.id)
            ref_price, ref_source = resolve_reference_price(db, profile)

            update_rows: list[dict] = []
            for item, new_loc in keep_items:
                new_cond = item.condition
                if new_cond and new_cond.strip().lower() in AUSTRIAN_STATES:
                    new_cond = None
                sp = item.effective_price if (item.is_auction and item.effective_price is not None) else item.price
                res = calculate_deal_score(
                    price=sp,
                    title=item.title,
                    description_short=item.description_short,
                    condition=new_cond,
                    reference_price=ref_price,
                    reference_source=ref_source,
                    first_seen_at=item.first_seen_at,
                    is_new=False,
                )
                if item.deal_score != res.score or item.condition != new_cond or item.location != new_loc:
                    update_rows.append(
                        {"id": item.id, "deal_score": res.score, "condition": new_cond, "location": new_loc}
                    )

            for chunk in _chunked(update_rows, 500):
                db.bulk_update_mappings(Listing, chunk)
            total_updated += len(update_rows)
            db.commit()

            if delete_ids or update_rows:
                logger.info(
                    "Profil '%s' bereinigt | entfernt: %d | behalten: %d | aktualisiert: %d",
                    profile.name,
                    len(delete_ids),
                    len(keep_items),
                    len(update_rows),
                )

        logger.info(
            "FERTIG | Gesamt entfernt: %d (davon Vinted-Ausland: %d) | Aktualisiert: %d | Pokemon-Tech verschoben: %d",
            total_deleted,
            total_vinted_foreign_removed,
            total_updated,
            moved_to_pkmn_tech,
        )


if __name__ == "__main__":
    configure_logging()
    run_data_cleanup(activate_vinted=True)
