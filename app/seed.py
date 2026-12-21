from __future__ import annotations

import logging
from datetime import timedelta

from sqlalchemy import select

from app.archive import archive_old_listings
from app.config import configure_logging
from app.database import SessionLocal, init_db
from app.models import Listing, PriceHistory, ReferencePrice, SearchProfile, utcnow
from app.worker import compute_content_hash

logger = logging.getLogger(__name__)


def seed_database() -> None:
    """
    Befuellt die Datenbank mit realistischen Start-Suchprofilen (ohne jegliche Secrets!),
    einigen historischen Verkaufsdaten (fuer sofort sichtbare Markt-Metriken) sowie einem
    Beispiel-Monatsarchiv im lokalen Cache zum sofortigen Testen des On-Demand-Loaders.
    """
    init_db()
    now = utcnow()

    with SessionLocal() as db:
        existing_profiles = list(db.scalars(select(SearchProfile)))
        if existing_profiles:
            logger.info("Datenbank enthaelt bereits %d Suchprofile. Seed uebersprungen.", len(existing_profiles))
            return

        profiles = [
            SearchProfile(
                name="Pokemon 151 & Sammlerkarten (Mock-Demo)",
                category="pokemon",
                platform="mock",
                keywords="pokemon 151",
                exclude_keywords=["defekt", "suche", "tausch", "verpackung", "leer", "bastler", "proxy"],
                min_price=15.0,
                max_price=250.0,
                target_price=65.0,
                reference_source="db_median",
                scan_interval_min=10,
                is_active=True,
                discord_webhook_env_key="DISCORD_WEBHOOK_POKEMON",
                min_score_for_alert=65,
            ),
            SearchProfile(
                name="Nintendo Switch OLED (Mock-Demo)",
                category="gaming",
                platform="mock",
                keywords="nintendo switch oled",
                exclude_keywords=["defekt", "suche", "tausch", "verpackung", "leer", "bastler"],
                min_price=100.0,
                max_price=300.0,
                target_price=210.0,
                reference_source="geizhals",
                geizhals_url="https://geizhals.at/?fs=nintendo+switch+oled",
                scan_interval_min=15,
                is_active=True,
                discord_webhook_env_key="DISCORD_WEBHOOK_GAMING",
                min_score_for_alert=70,
            ),
            SearchProfile(
                name="RTX 4070 Super Grafikkarten (Mock-Demo)",
                category="tech",
                platform="mock",
                keywords="rtx 4070 super",
                exclude_keywords=["defekt", "suche", "tausch", "verpackung", "leer", "bastler"],
                min_price=250.0,
                max_price=650.0,
                target_price=460.0,
                reference_source="geizhals",
                geizhals_url="https://geizhals.at/?fs=rtx+4070+super",
                scan_interval_min=15,
                is_active=True,
                discord_webhook_env_key="DISCORD_WEBHOOK_TECH",
                min_score_for_alert=70,
            ),
            # Beispiel fuer ein echtes Willhaben-Profil (standardmaessig pausiert fuer Offline-Start)
            SearchProfile(
                name="Willhaben: Nintendo Switch OLED (bereit zum Aktivieren)",
                category="gaming",
                platform="willhaben",
                keywords="nintendo switch oled",
                exclude_keywords=["defekt", "suche", "tausch", "verpackung", "leer", "bastler"],
                min_price=120.0,
                max_price=290.0,
                target_price=200.0,
                reference_source="db_median",
                scan_interval_min=15,
                is_active=False,
                discord_webhook_env_key="DISCORD_WEBHOOK_GAMING",
                min_score_for_alert=70,
            ),
        ]
        db.add_all(profiles)
        db.flush()

        # Beispiel-Geizhals-Referenzpreise vorbefuellen (Neupreise als Orientierung)
        db.add_all(
            [
                ReferencePrice(
                    profile_id=profiles[1].id,
                    source="geizhals",
                    reference_price=319.0,
                    sample_size=1,
                    updated_at=now,
                ),
                ReferencePrice(
                    profile_id=profiles[2].id,
                    source="geizhals",
                    reference_price=619.0,
                    sample_size=1,
                    updated_at=now,
                ),
            ]
        )

        # Ein paar juengst verkaufte Inserate (< 30 Tage) fuer den Sold-Tracker im Dashboard
        recent_sold = [
            Listing(
                profile_id=profiles[0].id,
                platform="mock",
                external_id="seed-sold-pkmn-1",
                title="Pokemon 151 Ultra Premium Kollektion Deutsch OVP",
                description_short="Schnell verkauft ueber PayLivery.",
                price=88.0,
                previous_price=105.0,
                currency="EUR",
                location="1060 Wien",
                condition="Neu / OVP",
                shipping_available=True,
                url="https://example.invalid/mock/seed-sold-pkmn-1",
                deal_score=84,
                content_hash=compute_content_hash("seed-sold-pkmn-1", 88.0, "Pokemon 151 Ultra Premium Kollektion Deutsch OVP"),
                status="removed_or_sold",
                missed_scans=3,
                first_seen_at=now - timedelta(days=5, minutes=42),
                last_seen_at=now - timedelta(days=5, minutes=12),
                removed_at=now - timedelta(days=5),
                time_online_minutes=42,
            ),
            Listing(
                profile_id=profiles[1].id,
                platform="mock",
                external_id="seed-sold-game-1",
                title="Nintendo Switch OLED + Pro Controller + Zelda TOTK",
                description_short="Komplettset in Top-Zustand.",
                price=185.0,
                previous_price=220.0,
                currency="EUR",
                location="8010 Graz",
                condition="Sehr gut",
                shipping_available=True,
                url="https://example.invalid/mock/seed-sold-game-1",
                deal_score=86,
                content_hash=compute_content_hash("seed-sold-game-1", 185.0, "Nintendo Switch OLED + Pro Controller + Zelda TOTK"),
                status="removed_or_sold",
                missed_scans=3,
                first_seen_at=now - timedelta(days=3, hours=2, minutes=15),
                last_seen_at=now - timedelta(days=3, minutes=20),
                removed_at=now - timedelta(days=3),
                time_online_minutes=135,
            ),
        ]
        db.add_all(recent_sold)
        db.flush()

        for sold_item in recent_sold:
            if sold_item.previous_price:
                db.add(
                    PriceHistory(
                        listing_id=sold_item.id,
                        price=sold_item.previous_price,
                        recorded_at=sold_item.first_seen_at,
                    )
                )
            db.add(
                PriceHistory(
                    listing_id=sold_item.id,
                    price=sold_item.price,
                    recorded_at=sold_item.last_seen_at,
                )
            )

        # Ein paar aeltere verkaufte Inserate (> 45 Tage) fuer ein sofort testbares Monats-Archiv
        old_removed_at = now - timedelta(days=48)
        old_sold = [
            Listing(
                profile_id=profiles[0].id,
                platform="mock",
                external_id="seed-arch-pkmn-1",
                title="Pokemon 151 Booster Display Japanisch Sealed",
                description_short="Historischer Deal aus dem Vormonat.",
                price=54.0,
                previous_price=68.0,
                currency="EUR",
                location="4020 Linz",
                condition="Neu / OVP",
                shipping_available=True,
                url="https://example.invalid/mock/seed-arch-pkmn-1",
                deal_score=82,
                content_hash=compute_content_hash("seed-arch-pkmn-1", 54.0, "Pokemon 151 Booster Display Japanisch Sealed"),
                status="removed_or_sold",
                missed_scans=3,
                first_seen_at=old_removed_at - timedelta(minutes=28),
                last_seen_at=old_removed_at - timedelta(minutes=5),
                removed_at=old_removed_at,
                time_online_minutes=28,
            ),
            Listing(
                profile_id=profiles[2].id,
                platform="mock",
                external_id="seed-arch-tech-1",
                title="ASUS Dual RTX 4070 Super OC 12GB",
                description_short="Gebraucht gekauft, nach 95 Min weg.",
                price=420.0,
                previous_price=470.0,
                currency="EUR",
                location="1020 Wien",
                condition="Sehr gut",
                shipping_available=True,
                url="https://example.invalid/mock/seed-arch-tech-1",
                deal_score=81,
                content_hash=compute_content_hash("seed-arch-tech-1", 420.0, "ASUS Dual RTX 4070 Super OC 12GB"),
                status="removed_or_sold",
                missed_scans=3,
                first_seen_at=old_removed_at - timedelta(minutes=95),
                last_seen_at=old_removed_at - timedelta(minutes=10),
                removed_at=old_removed_at,
                time_online_minutes=95,
            ),
        ]
        db.add_all(old_sold)
        db.flush()

        for old_item in old_sold:
            db.add(
                PriceHistory(
                    listing_id=old_item.id,
                    price=old_item.previous_price or old_item.price,
                    recorded_at=old_item.first_seen_at,
                )
            )
            db.add(
                PriceHistory(
                    listing_id=old_item.id,
                    price=old_item.price,
                    recorded_at=old_item.last_seen_at,
                )
            )

        db.commit()
        logger.info("Seed erfolgreich: %d Suchprofile + Demo-Historie angelegt.", len(profiles))

    # Die > 45 Tage alten Demo-Inserate direkt einmal lokal archivieren, damit 'Archiv-Monate laden' sofort klappt
    archive_old_listings(after_days=30, dry_run=False, allow_local_archive=True)


if __name__ == "__main__":
    configure_logging()
    seed_database()
