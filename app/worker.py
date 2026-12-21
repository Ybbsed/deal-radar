from __future__ import annotations

import argparse
import hashlib
import logging
import random
import time
from datetime import datetime, timedelta, timezone

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.adapters import GeizhalsAdapter, RawListing, ScanResult, get_platform_adapter
from app.config import configure_logging, get_settings
from app.database import SessionLocal, init_db
from app.filters import matches_profile_excludes, matches_profile_relevance
from app.models import Listing, PriceHistory, ReferencePrice, ScanLog, SearchProfile, utcnow
from app.notifier import DiscordNotifier
from app.scoring import calculate_deal_score, refresh_db_medians, resolve_reference_price

logger = logging.getLogger(__name__)

SOLD_MISSED_SCANS_THRESHOLD = 3
MAX_DETAIL_FETCHES_PER_PROFILE = 8


def _chunked(seq: list, size: int = 500):
    for i in range(0, len(seq), size):
        yield seq[i : i + size]


def compute_content_hash(external_id: str, price: float, title: str) -> str:
    raw = f"{external_id}|{price:.2f}|{title.strip()}".encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def is_profile_due(profile: SearchProfile, now: datetime, jitter_ratio: float, force: bool = False) -> bool:
    if force or profile.last_scanned_at is None:
        return True
    last = (
        profile.last_scanned_at
        if profile.last_scanned_at.tzinfo
        else profile.last_scanned_at.replace(tzinfo=timezone.utc)
    )
    factor = random.uniform(max(0.5, 1.0 - jitter_ratio), 1.0 + jitter_ratio)
    due_at = last + timedelta(minutes=profile.scan_interval_min * factor)
    return now >= due_at


def passes_profile_filters(profile: SearchProfile, item: RawListing) -> bool:
    if profile.min_price is not None and item.price < profile.min_price:
        return False
    if profile.max_price is not None and item.price > profile.max_price:
        return False
    if matches_profile_excludes(item.title, item.description_short, profile.exclude_keywords):
        return False
    if not matches_profile_relevance(profile.name, profile.category, item.title, item.description_short):
        return False
    return True


def _refresh_geizhals_reference_if_needed(db: Session, profile: SearchProfile) -> None:
    if not profile.geizhals_url:
        return
    adapter = GeizhalsAdapter()
    ref_price = adapter.fetch_reference_price(profile.geizhals_url)
    if ref_price is None or ref_price <= 0:
        return

    now = utcnow()
    existing = db.scalar(
        select(ReferencePrice).where(
            ReferencePrice.profile_id == profile.id,
            ReferencePrice.source == "geizhals",
        )
    )
    if existing:
        existing.reference_price = ref_price
        existing.sample_size = 1
        existing.updated_at = now
    else:
        db.add(
            ReferencePrice(
                profile_id=profile.id,
                source="geizhals",
                reference_price=ref_price,
                sample_size=1,
                updated_at=now,
            )
        )
    db.flush()


def scan_profile(
    db: Session,
    profile: SearchProfile,
    notifier: DiscordNotifier,
    query_cache: dict[tuple, ScanResult],
) -> ScanLog:
    started = time.perf_counter()
    now = utcnow()
    adapter = get_platform_adapter(profile.platform)

    is_baseline = profile.last_scanned_at is None
    previous_ok_scans = (
        db.scalar(
            select(func.count(ScanLog.id)).where(
                ScanLog.profile_id == profile.id,
                ScanLog.status == "ok",
            )
        )
        or 0
    )

    query_key = (
        profile.platform.lower(),
        (profile.query_url or "").strip().lower(),
        (profile.keywords or "").strip().lower(),
        profile.min_price,
        profile.max_price,
    )
    if query_key in query_cache and profile.platform.lower() != "mock":
        scan_result = query_cache[query_key]
        logger.info("Query-Cache-Hit fuer Profil #%s (%s)", profile.id, profile.name)
    else:
        scan_result = adapter.fetch_listings(
            profile,
            is_baseline=is_baseline,
            scan_tick=int(previous_ok_scans),
        )
        if profile.platform.lower() != "mock":
            query_cache[query_key] = scan_result

    new_count = 0
    updated_count = 0
    found_count = 0
    detail_fetches = 0

    if scan_result.status == "ok":
        _refresh_geizhals_reference_if_needed(db, profile)
        ref_price, ref_source = resolve_reference_price(db, profile)

        filtered_items = [item for item in scan_result.listings if passes_profile_filters(profile, item)]
        found_count = len(filtered_items)
        seen_external_ids: set[str] = {item.external_id for item in filtered_items}

        # PERFORMANCE-FIX (wichtig fuer GitHub Actions US -> Neon EU Latenz!):
        # Alle bereits bekannten Inserate in EINEM Batch-SELECT statt N Einzel-Queries laden.
        existing_map: dict[str, Listing] = {}
        all_ext_ids = list(seen_external_ids)
        for chunk in _chunked(all_ext_ids, 500):
            rows = db.scalars(
                select(Listing).where(
                    Listing.platform == profile.platform,
                    Listing.external_id.in_(chunk),
                )
            )
            for row in rows:
                existing_map[row.external_id] = row

        newly_created: list[tuple[Listing, object]] = []

        for raw in filtered_items:
            content_hash = compute_content_hash(raw.external_id, raw.price, raw.title)
            existing = existing_map.get(raw.external_id)

            if existing is None:
                if (
                    not is_baseline
                    and not raw.description_short
                    and detail_fetches < MAX_DETAIL_FETCHES_PER_PROFILE
                ):
                    enriched = adapter.fetch_detail(raw)
                    detail_fetches += 1
                else:
                    enriched = raw

                if enriched is not raw and not passes_profile_filters(profile, enriched):
                    continue

                score_info = calculate_deal_score(
                    price=enriched.price,
                    title=enriched.title,
                    description_short=enriched.description_short,
                    condition=enriched.condition,
                    reference_price=ref_price,
                    reference_source=ref_source,
                    is_new=True,
                )

                listing = Listing(
                    profile_id=profile.id,
                    platform=enriched.platform,
                    external_id=enriched.external_id,
                    title=enriched.title[:300],
                    description_short=(enriched.description_short or "")[:1000] or None,
                    price=enriched.price,
                    previous_price=None,
                    currency=enriched.currency or "EUR",
                    location=enriched.location,
                    condition=enriched.condition,
                    shipping_available=bool(enriched.shipping_available),
                    url=enriched.url,
                    image_url=enriched.image_url,
                    deal_score=score_info.score,
                    content_hash=content_hash,
                    status="active",
                    missed_scans=0,
                    first_seen_at=now,
                    last_seen_at=now,
                )
                db.add(listing)
                existing_map[raw.external_id] = listing
                newly_created.append((listing, score_info))
                new_count += 1
            else:
                existing.last_seen_at = now
                existing.missed_scans = 0
                if existing.status == "removed_or_sold":
                    existing.status = "active"
                    existing.removed_at = None
                    existing.time_online_minutes = None

                price_changed = abs(existing.price - raw.price) > 0.001
                hash_changed = existing.content_hash != content_hash

                if price_changed or hash_changed:
                    if not raw.description_short and detail_fetches < MAX_DETAIL_FETCHES_PER_PROFILE:
                        enriched = adapter.fetch_detail(raw)
                        detail_fetches += 1
                    else:
                        enriched = raw
                    old_price = existing.price

                    if price_changed:
                        existing.previous_price = old_price
                        existing.price = enriched.price
                        db.add(PriceHistory(listing_id=existing.id, price=enriched.price, recorded_at=now))

                    existing.title = enriched.title[:300]
                    if enriched.description_short:
                        existing.description_short = enriched.description_short[:1000]
                    existing.location = enriched.location or existing.location
                    existing.condition = enriched.condition or existing.condition
                    existing.shipping_available = bool(enriched.shipping_available)
                    existing.image_url = enriched.image_url or existing.image_url
                    existing.content_hash = content_hash

                    score_info = calculate_deal_score(
                        price=existing.price,
                        title=existing.title,
                        description_short=existing.description_short,
                        condition=existing.condition,
                        reference_price=ref_price,
                        reference_source=ref_source,
                        first_seen_at=existing.first_seen_at,
                        is_new=False,
                    )
                    existing.deal_score = score_info.score
                    updated_count += 1

                    if price_changed and existing.price < old_price:
                        notifier.notify_price_drop(profile, existing, old_price, score_info)

        # Alle neuen Listings in EINEM Flush speichern -> IDs fuer PriceHistory verfuegbar
        if newly_created:
            db.flush()
            for listing, score_info in newly_created:
                db.add(PriceHistory(listing_id=listing.id, price=listing.price, recorded_at=now))
                if not is_baseline or profile.platform.lower() == "mock":
                    msg_id = notifier.notify_new_deal(profile, listing, score_info)
                    if msg_id:
                        listing.discord_message_id = msg_id

        if scan_result.is_complete and not is_baseline:
            active_listings = list(
                db.scalars(
                    select(Listing).where(
                        Listing.profile_id == profile.id,
                        Listing.status.in_(["active", "saved"]),
                    )
                )
            )
            for item in active_listings:
                if item.external_id not in seen_external_ids:
                    item.missed_scans += 1
                    if item.missed_scans >= SOLD_MISSED_SCANS_THRESHOLD:
                        item.status = "removed_or_sold"
                        item.removed_at = now
                        fs = (
                            item.first_seen_at
                            if item.first_seen_at.tzinfo
                            else item.first_seen_at.replace(tzinfo=timezone.utc)
                        )
                        item.time_online_minutes = max(1, int((now - fs).total_seconds() // 60))
                        updated_count += 1
                        logger.info(
                            "Sold-Tracker: Inserat '%s' nach %d missed_scans als removed_or_sold markiert (Online: %d Min).",
                            item.title[:60],
                            item.missed_scans,
                            item.time_online_minutes,
                        )

        profile.last_scanned_at = now
        db.flush()
        refresh_db_medians(db, profile.id)

        if is_baseline:
            ref_price, ref_source = resolve_reference_price(db, profile)
            if ref_price is not None:
                for listing in db.scalars(select(Listing).where(Listing.profile_id == profile.id)):
                    re_score = calculate_deal_score(
                        price=listing.price,
                        title=listing.title,
                        description_short=listing.description_short,
                        condition=listing.condition,
                        reference_price=ref_price,
                        reference_source=ref_source,
                        first_seen_at=listing.first_seen_at,
                        is_new=True,
                    )
                    listing.deal_score = re_score.score
            if profile.platform.lower() != "mock":
                logger.info(
                    "Baseline-Scan fuer '%s' abgeschlossen (%d Inserate gespeichert; Discord-Alerts starten ab dem naechsten Delta-Scan).",
                    profile.name,
                    new_count,
                )

    duration_ms = int((time.perf_counter() - started) * 1000)
    log_entry = ScanLog(
        profile_id=profile.id,
        platform=profile.platform,
        status=scan_result.status,
        found_count=found_count,
        new_count=new_count,
        updated_count=updated_count,
        duration_ms=duration_ms,
        error_message=scan_result.error_message,
        created_at=now,
    )
    db.add(log_entry)
    db.commit()

    logger.info(
        "Scan abgeschlossen | Profil #%d '%s' (%s) | status=%s | found=%d new=%d updated=%d | %dms",
        profile.id,
        profile.name,
        profile.platform,
        log_entry.status,
        found_count,
        new_count,
        updated_count,
        duration_ms,
    )
    return log_entry


def run_once(force: bool = False, profile_id: int | None = None) -> list[ScanLog]:
    init_db()
    settings = get_settings()
    notifier = DiscordNotifier()
    now = utcnow()
    logs: list[ScanLog] = []
    query_cache: dict[tuple, ScanResult] = {}

    with SessionLocal() as db:
        stmt = select(SearchProfile).where(SearchProfile.is_active.is_(True))
        if profile_id is not None:
            stmt = select(SearchProfile).where(SearchProfile.id == profile_id)
        profiles = list(db.scalars(stmt.order_by(SearchProfile.id)))

        if not profiles:
            logger.info("Keine aktiven Suchprofile gefunden. Tipp: `python -m app.seed_profiles` ausfuehren.")
            return logs

        for profile in profiles:
            if not is_profile_due(profile, now, settings.scan_jitter_ratio, force=force):
                logger.debug(
                    "Profil #%d '%s' noch nicht faellig (Intervall %d Min).",
                    profile.id,
                    profile.name,
                    profile.scan_interval_min,
                )
                continue
            log_entry = scan_profile(db, profile, notifier, query_cache)
            logs.append(log_entry)

    return logs


def main() -> None:
    configure_logging()
    parser = argparse.ArgumentParser(description="AT-Deal-Radar zustandsloser Scan-Worker")
    parser.add_argument(
        "--run-once",
        action="store_true",
        default=True,
        help="Fuehrt genau einen Scan-Durchlauf ueber alle faelligen Profile aus (Standard fuer GitHub Actions).",
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="Ignoriert scan_interval_min/Jitter und scannt alle aktiven Profile sofort.",
    )
    parser.add_argument(
        "--profile-id",
        type=int,
        default=None,
        help="Optional: nur ein einzelnes Suchprofil nach ID scannen.",
    )
    args = parser.parse_args()

    logs = run_once(force=args.force, profile_id=args.profile_id)
    logger.info("Worker-Lauf beendet. %d Profil(e) gescannt.", len(logs))


if __name__ == "__main__":
    main()
