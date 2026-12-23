from __future__ import annotations

import argparse
import hashlib
import logging
import random
import time
from datetime import datetime, timedelta, timezone

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.adapters import (
    AUCTION_PLATFORMS,
    JAPAN_PLATFORMS,
    GeizhalsAdapter,
    RawListing,
    ScanResult,
    compute_effective_price,
    get_platform_adapter,
)
from app.ai_filter import AIGatekeeper
from app.config import configure_logging, get_settings
from app.database import SessionLocal, init_db
from app.filters import matches_profile_excludes, matches_profile_relevance
from app.models import Listing, PriceHistory, ReferencePrice, ScanLog, SearchProfile, utcnow
from app.notifier import DiscordNotifier
from app.scoring import calculate_deal_score, refresh_db_medians, resolve_reference_price
from app.wishlist_sniper import WishlistMatch, match_wishlist_listing

logger = logging.getLogger(__name__)

SOLD_MISSED_SCANS_THRESHOLD = 3
MAX_DETAIL_FETCHES_PER_PROFILE = 6
MAX_FOREIGN_AI_CHECKS_PER_PROFILE = 12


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
    compare_price = item.effective_price if (item.is_auction and item.effective_price is not None) else item.price
    if profile.min_price is not None and compare_price < profile.min_price:
        return False
    if profile.max_price is not None and compare_price > profile.max_price:
        return False
    if matches_profile_excludes(item.title, item.description_short, profile.exclude_keywords):
        return False

    # Dedizierte Wishlist-Profile behalten AUSSCHLIESSLICH echte brutale Wishlist-Treffer!
    if (profile.category or "").lower() == "wishlist":
        return (
            match_wishlist_listing(
                title=item.title,
                description_short=item.description_short,
                price=compare_price,
                platform=item.platform,
                location=item.location,
            )
            is not None
        )

    if not matches_profile_relevance(profile.name, profile.category, item.title, item.description_short):
        return False
    return True


def _is_auction_ending_soon(ends_at: datetime | None, now: datetime, window_minutes: int) -> bool:
    if ends_at is None:
        return False
    end_utc = ends_at if ends_at.tzinfo else ends_at.replace(tzinfo=timezone.utc)
    remaining_min = (end_utc - now).total_seconds() / 60.0
    return 0.0 < remaining_min <= float(window_minutes)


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


def _process_wishlist_queue(
    *,
    profile: SearchProfile,
    notifier: DiscordNotifier,
    gatekeeper: AIGatekeeper,
    wishlist_queue: list[tuple[Listing, WishlistMatch, float | None]],
    dismiss_on_reject: bool = False,
) -> int:
    """
    Verifiziert brutale Wishlist-Kandidaten via Gemini (Fail-Closed) und schickt
    bestaetigte Treffer EXKLUSIV in DISCORD_WEBHOOK_SUPER_HOT!
    """
    if not wishlist_queue:
        return 0

    verifications = gatekeeper.verify_wishlist_matches(
        [
            {
                "id": l.external_id,
                "wishlist_title": m.item_title,
                "criteria": m.criteria,
                "limit_eur": m.limit_eur,
                "title": l.title,
                "price": l.price,
                "description": l.description_short,
                "platform": l.platform,
                "location": l.location,
            }
            for l, m, _ in wishlist_queue
        ]
    )

    sent = 0
    for listing, match, old_price in wishlist_queue:
        ver = verifications.get(listing.external_id)
        if ver is None or not ver.confirmed:
            if dismiss_on_reject:
                listing.status = "dismissed"
            logger.info(
                "Wishlist-Sniper abgelehnt | '%s' (%.2f € vs. Limit %.0f €) | Grund: %s",
                listing.title[:65],
                listing.price,
                match.limit_eur,
                (ver.note if ver else "unbestaetigt"),
            )
            continue

        logger.info(
            "🎯 WISHLIST SNIPER TREFFER | %s | '%.60s' fuer %.2f € (Limit ≤ %.0f €)!",
            match.item_title,
            listing.title,
            listing.price,
            match.limit_eur,
        )
        msg_id = notifier.notify_wishlist_hit(
            profile,
            listing,
            match,
            ai_note=ver.note,
            old_price=old_price,
        )
        if msg_id and not listing.discord_message_id:
            listing.discord_message_id = msg_id
        sent += 1

    return sent


def scan_profile(
    db: Session,
    profile: SearchProfile,
    notifier: DiscordNotifier,
    gatekeeper: AIGatekeeper,
    query_cache: dict[tuple, ScanResult],
) -> ScanLog:
    started = time.perf_counter()
    now = utcnow()
    settings = get_settings()
    adapter = get_platform_adapter(profile.platform)

    is_baseline = profile.last_scanned_at is None
    is_auction_platform = profile.platform.lower() in AUCTION_PLATFORMS
    is_japan_profile = profile.platform.lower() in JAPAN_PLATFORMS or (profile.category or "").lower().startswith("japan_")
    is_wishlist_profile = (profile.category or "").lower() == "wishlist"
    is_vinted = profile.platform.lower() == "vinted"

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
    foreign_skipped = 0

    if scan_result.status == "ok":
        _refresh_geizhals_reference_if_needed(db, profile)
        ref_price, ref_source = resolve_reference_price(db, profile)

        filtered_items = [item for item in scan_result.listings if passes_profile_filters(profile, item)]
        found_count = len(filtered_items)
        seen_external_ids: set[str] = {item.external_id for item in filtered_items}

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
        foreign_queue: list[tuple[RawListing, object, str]] = []
        wishlist_drop_queue: list[tuple[Listing, WishlistMatch, float | None]] = []

        for raw in filtered_items:
            content_hash = compute_content_hash(raw.external_id, raw.price, raw.title)
            existing = existing_map.get(raw.external_id)
            is_auc = bool(raw.is_auction or is_auction_platform)
            eff_price = (
                raw.effective_price
                if raw.effective_price is not None
                else (compute_effective_price(raw.price, raw.buyer_premium_pct, raw.vat_pct) if is_auc else None)
            )

            if existing is None:
                enriched = raw
                if (
                    is_vinted
                    and raw.is_foreign
                    and raw.country_code is None
                    and not is_baseline
                    and detail_fetches < MAX_DETAIL_FETCHES_PER_PROFILE
                ):
                    enriched = adapter.fetch_detail(raw)
                    detail_fetches += 1
                    if not passes_profile_filters(profile, enriched):
                        continue

                score_price = eff_price if (is_auc and eff_price is not None) else enriched.price
                score_info = calculate_deal_score(
                    price=score_price,
                    title=enriched.title,
                    description_short=enriched.description_short,
                    condition=enriched.condition,
                    reference_price=ref_price,
                    reference_source=ref_source,
                    is_new=True,
                )

                if is_vinted and enriched.is_foreign:
                    # Auslands-Vinted darf in Wishlist-Profilen nicht rein (Fremdsprachen/Porto!)
                    if is_wishlist_profile or is_baseline or not gatekeeper.is_active:
                        foreign_skipped += 1
                        continue
                    if score_info.score >= profile.min_score_for_alert:
                        foreign_queue.append((enriched, score_info, content_hash))
                    else:
                        foreign_skipped += 1
                    continue

                if (
                    not is_baseline
                    and not is_vinted
                    and not is_japan_profile
                    and not enriched.description_short
                    and detail_fetches < MAX_DETAIL_FETCHES_PER_PROFILE
                ):
                    enriched = adapter.fetch_detail(enriched)
                    detail_fetches += 1
                    if not passes_profile_filters(profile, enriched):
                        continue

                # Wishlist-Treffer bekommen automatisch hohen Score fuer die Anzeige im Dashboard
                final_score = 95 if is_wishlist_profile else score_info.score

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
                    is_auction=is_auc,
                    ends_at=enriched.ends_at,
                    bid_count=enriched.bid_count,
                    buyer_premium_pct=enriched.buyer_premium_pct,
                    vat_pct=enriched.vat_pct,
                    effective_price=eff_price,
                    deal_score=final_score,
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
                if existing.status == "dismissed":
                    existing.last_seen_at = now
                    continue

                existing.last_seen_at = now
                existing.missed_scans = 0
                if existing.status == "removed_or_sold":
                    existing.status = "active"
                    existing.removed_at = None
                    existing.time_online_minutes = None

                if is_auc or is_japan_profile:
                    if raw.ends_at is not None:
                        existing.ends_at = raw.ends_at
                    if raw.bid_count is not None:
                        existing.bid_count = raw.bid_count
                    if eff_price is not None:
                        existing.effective_price = eff_price
                if is_auc:
                    existing.is_auction = True
                    existing.buyer_premium_pct = raw.buyer_premium_pct
                    existing.vat_pct = raw.vat_pct

                price_changed = abs(existing.price - raw.price) > 0.001
                hash_changed = existing.content_hash != content_hash

                if price_changed or hash_changed:
                    if not is_vinted and not is_japan_profile and not raw.description_short and detail_fetches < MAX_DETAIL_FETCHES_PER_PROFILE:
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
                    if enriched.description_short and not (existing.description_short or "").startswith("DE: "):
                        existing.description_short = enriched.description_short[:1000]
                    existing.location = enriched.location or existing.location
                    existing.condition = enriched.condition or existing.condition
                    existing.shipping_available = bool(enriched.shipping_available)
                    existing.image_url = enriched.image_url or existing.image_url
                    existing.content_hash = content_hash

                    score_price = eff_price if (is_auc and eff_price is not None) else existing.price
                    score_info = calculate_deal_score(
                        price=score_price,
                        title=existing.title,
                        description_short=existing.description_short,
                        condition=existing.condition,
                        reference_price=ref_price,
                        reference_source=ref_source,
                        first_seen_at=existing.first_seen_at,
                        is_new=False,
                    )
                    existing.deal_score = 95 if is_wishlist_profile else score_info.score
                    updated_count += 1

                    if not is_auc and not is_japan_profile and price_changed and existing.price < old_price and existing.status != "dismissed":
                        if not is_wishlist_profile:
                            notifier.notify_price_drop(profile, existing, old_price, score_info)
                        # Preisdrop-Sniper: Wenn ein Preis jetzt unter dein Brutal-Wishlist-Limit faellt!
                        wl_drop_match = match_wishlist_listing(
                            title=existing.title,
                            description_short=existing.description_short,
                            price=existing.price,
                            platform=existing.platform,
                            location=existing.location,
                        )
                        if wl_drop_match is not None and old_price > wl_drop_match.limit_eur:
                            wishlist_drop_queue.append((existing, wl_drop_match, old_price))

        # Preisdrop-Wishlist-Sniper ausfuehren
        if wishlist_drop_queue and not is_baseline:
            _process_wishlist_queue(
                profile=profile,
                notifier=notifier,
                gatekeeper=gatekeeper,
                wishlist_queue=wishlist_drop_queue,
                dismiss_on_reject=False,
            )

        # Auslands-Vinted VIP-Check ueber Gemini
        if foreign_queue:
            foreign_queue.sort(key=lambda tup: tup[1].score, reverse=True)
            to_check = foreign_queue[:MAX_FOREIGN_AI_CHECKS_PER_PROFILE]
            foreign_skipped += max(0, len(foreign_queue) - len(to_check))

            ai_foreign = gatekeeper.evaluate_batch(
                profile_name=profile.name,
                category=profile.category,
                candidates=[
                    {
                        "id": raw_item.external_id,
                        "platform": raw_item.platform,
                        "title": raw_item.title,
                        "price": raw_item.price,
                        "description": raw_item.description_short,
                        "score": sc.score,
                        "is_foreign": True,
                        "location": raw_item.location,
                        "country_code": raw_item.country_code,
                    }
                    for raw_item, sc, _ in to_check
                ],
            )

            approved_foreign: list[tuple[Listing, object, object]] = []
            for raw_item, sc, chash in to_check:
                dec = ai_foreign.get(raw_item.external_id)
                approved = bool(dec and dec.keep)
                if approved:
                    loc_tag = raw_item.location or "Vinted (Ausland)"
                    if "KI-Tipp" not in loc_tag:
                        loc_tag = f"{loc_tag} · KI-Tipp"
                    listing = Listing(
                        profile_id=profile.id,
                        platform=raw_item.platform,
                        external_id=raw_item.external_id,
                        title=raw_item.title[:300],
                        description_short=(raw_item.description_short or "")[:1000] or None,
                        price=raw_item.price,
                        previous_price=None,
                        currency=raw_item.currency or "EUR",
                        location=loc_tag[:160],
                        condition=raw_item.condition,
                        shipping_available=True,
                        url=raw_item.url,
                        image_url=raw_item.image_url,
                        is_auction=False,
                        deal_score=sc.score,
                        content_hash=chash,
                        status="active",
                        missed_scans=0,
                        first_seen_at=now,
                        last_seen_at=now,
                    )
                    db.add(listing)
                    existing_map[raw_item.external_id] = listing
                    approved_foreign.append((listing, sc, dec))
                    new_count += 1
                else:
                    stub = Listing(
                        profile_id=profile.id,
                        platform=raw_item.platform,
                        external_id=raw_item.external_id,
                        title=raw_item.title[:300],
                        description_short=None,
                        price=raw_item.price,
                        currency=raw_item.currency or "EUR",
                        location=raw_item.location,
                        condition=raw_item.condition,
                        shipping_available=True,
                        url=raw_item.url,
                        image_url=None,
                        is_auction=False,
                        deal_score=sc.score,
                        content_hash=chash,
                        status="dismissed",
                        missed_scans=0,
                        first_seen_at=now,
                        last_seen_at=now,
                    )
                    db.add(stub)
                    existing_map[raw_item.external_id] = stub
                    foreign_skipped += 1

            if approved_foreign:
                db.flush()
                for listing, sc, dec in approved_foreign:
                    db.add(PriceHistory(listing_id=listing.id, price=listing.price, recorded_at=now))
                    note_txt = f"🌍 Auslands-Empfehlung: {dec.reason}" if dec.reason else "🌍 Auslands-Empfehlung (Gemini)"
                    is_hot = bool(dec.super_hot)
                    msg_id = notifier.notify_new_deal(
                        profile,
                        listing,
                        sc,
                        ai_note=note_txt,
                        is_super_hot=is_hot,
                        super_hot_pitch=dec.super_hot_pitch if is_hot else None,
                    )
                    if msg_id:
                        listing.discord_message_id = msg_id

        # Neue Inserate verarbeiten
        if newly_created:
            db.flush()
            for listing, _ in newly_created:
                db.add(PriceHistory(listing_id=listing.id, price=listing.price, recorded_at=now))

            if not is_baseline or profile.platform.lower() == "mock":
                # --- FALL A: Dediziertes Wishlist-Sniper-Profil ---
                if is_wishlist_profile:
                    wl_candidates: list[tuple[Listing, WishlistMatch, float | None]] = []
                    for listing, _ in newly_created:
                        m = match_wishlist_listing(
                            title=listing.title,
                            description_short=listing.description_short,
                            price=listing.price,
                            platform=listing.platform,
                            location=listing.location,
                        )
                        if m is not None:
                            wl_candidates.append((listing, m, None))
                    _process_wishlist_queue(
                        profile=profile,
                        notifier=notifier,
                        gatekeeper=gatekeeper,
                        wishlist_queue=wl_candidates,
                        dismiss_on_reject=True,
                    )
                else:
                    # --- FALL B: Normale AT/EU/Auktion/Japan Profile + PASSIVER Wishlist-Sniper! ---
                    alert_queue: list[tuple[Listing, object, bool]] = []
                    passive_wishlist_queue: list[tuple[Listing, WishlistMatch, float | None]] = []

                    for listing, score_info in newly_created:
                        # Passiv-Sniper prueft JEDES neue Inserat (auch unter Score 70!) gegen app/wishlist.json!
                        if not is_japan_profile:
                            check_price = (
                                listing.effective_price
                                if (listing.is_auction and listing.effective_price is not None)
                                else listing.price
                            )
                            wl_m = match_wishlist_listing(
                                title=listing.title,
                                description_short=listing.description_short,
                                price=check_price,
                                platform=listing.platform,
                                location=listing.location,
                            )
                            if wl_m is not None:
                                passive_wishlist_queue.append((listing, wl_m, None))

                        if listing.is_auction:
                            ending_soon = _is_auction_ending_soon(
                                listing.ends_at, now, settings.auction_alert_minutes_before_end
                            )
                            if ending_soon or (
                                listing.ends_at is None and listing.deal_score >= profile.min_score_for_alert
                            ):
                                alert_queue.append((listing, score_info, ending_soon))
                        elif listing.deal_score >= profile.min_score_for_alert:
                            alert_queue.append((listing, score_info, False))

                    if alert_queue:
                        ai_decisions = gatekeeper.evaluate_batch(
                            profile_name=profile.name,
                            category=profile.category,
                            candidates=[
                                {
                                    "id": l.external_id,
                                    "platform": l.platform,
                                    "title": l.title,
                                    "price": l.price,
                                    "effective_price": l.effective_price,
                                    "description": l.description_short,
                                    "score": l.deal_score,
                                    "location": l.location,
                                    "is_foreign": False,
                                    "is_japan": is_japan_profile,
                                }
                                for l, _, _ in alert_queue
                            ],
                        )

                        for listing, score_info, ending_soon in alert_queue:
                            decision = ai_decisions.get(listing.external_id)
                            if decision and not decision.keep:
                                listing.status = "dismissed"
                                logger.info(
                                    "KI-Gatekeeper aussortiert | '%s' (%.2f €) | Grund: %s",
                                    listing.title[:65],
                                    listing.price,
                                    decision.reason or "unpassend",
                                )
                                continue

                            ai_note = decision.reason if decision else None
                            tr_title = decision.translated_title if decision else None
                            is_hot = bool(decision and decision.keep and decision.super_hot)
                            hot_pitch = decision.super_hot_pitch if is_hot else None

                            if is_japan_profile and tr_title:
                                prev_desc = listing.description_short or ""
                                if not prev_desc.startswith("DE: "):
                                    listing.description_short = (
                                        f"DE: {tr_title} | {prev_desc}" if prev_desc else f"DE: {tr_title}"
                                    )[:1000]

                            if is_hot:
                                logger.info(
                                    "🚨 GEMINI SUPER-HOT (-> TOP_DEALS) | '%s' (%.2f €) | %s",
                                    (tr_title or listing.title)[:65],
                                    listing.effective_price if listing.effective_price else listing.price,
                                    hot_pitch or ai_note or "Top-Schnapper",
                                )

                            if is_japan_profile:
                                msg_id = notifier.notify_japan_deal(
                                    profile,
                                    listing,
                                    score_info,
                                    ai_note=ai_note,
                                    translated_title=tr_title,
                                    is_super_hot=is_hot,
                                    super_hot_pitch=hot_pitch,
                                )
                            elif listing.is_auction:
                                msg_id = notifier.notify_auction_alert(
                                    profile,
                                    listing,
                                    score_info,
                                    is_ending_soon=ending_soon,
                                    ai_note=ai_note,
                                    is_super_hot=is_hot,
                                    super_hot_pitch=hot_pitch,
                                )
                            else:
                                msg_id = notifier.notify_new_deal(
                                    profile,
                                    listing,
                                    score_info,
                                    ai_note=ai_note,
                                    is_super_hot=is_hot,
                                    super_hot_pitch=hot_pitch,
                                )
                            if msg_id:
                                listing.discord_message_id = msg_id

                    # Passiv-Wishlist-Treffer (nur fuer nicht aussortierte Inserate!)
                    active_wl_queue = [
                        (l, m, op) for l, m, op in passive_wishlist_queue if l.status != "dismissed"
                    ]
                    if active_wl_queue:
                        _process_wishlist_queue(
                            profile=profile,
                            notifier=notifier,
                            gatekeeper=gatekeeper,
                            wishlist_queue=active_wl_queue,
                            dismiss_on_reject=False,
                        )

        # Last-Minute-Auktions-Check (nur AT/DE Auktionsplattformen)
        if is_auction_platform and not is_baseline:
            window_end = now + timedelta(minutes=settings.auction_alert_minutes_before_end)
            ending_candidates = list(
                db.scalars(
                    select(Listing).where(
                        Listing.profile_id == profile.id,
                        Listing.is_auction.is_(True),
                        Listing.status.in_(["active", "saved"]),
                        Listing.discord_message_id.is_(None),
                        Listing.ends_at.is_not(None),
                        Listing.ends_at > now,
                        Listing.ends_at <= window_end,
                    )
                )
            )
            eligible_ending = []
            for auc in ending_candidates:
                eff = auc.effective_price if auc.effective_price is not None else auc.price
                under_target = profile.target_price is not None and eff <= profile.target_price
                if under_target or auc.deal_score >= profile.min_score_for_alert:
                    sc = calculate_deal_score(
                        price=eff,
                        title=auc.title,
                        description_short=auc.description_short,
                        condition=auc.condition,
                        reference_price=ref_price,
                        reference_source=ref_source,
                        first_seen_at=auc.first_seen_at,
                        is_new=False,
                    )
                    eligible_ending.append((auc, sc))

            if eligible_ending:
                ai_end = gatekeeper.evaluate_batch(
                    profile_name=profile.name,
                    category=profile.category,
                    candidates=[
                        {
                            "id": a.external_id,
                            "platform": a.platform,
                            "title": a.title,
                            "price": a.price,
                            "effective_price": a.effective_price,
                            "description": a.description_short,
                            "score": a.deal_score,
                            "is_foreign": False,
                        }
                        for a, _ in eligible_ending
                    ],
                )
                for auc, sc in eligible_ending:
                    dec = ai_end.get(auc.external_id)
                    if dec and not dec.keep:
                        auc.status = "dismissed"
                        continue
                    is_hot = bool(dec and dec.keep and dec.super_hot)
                    msg_id = notifier.notify_auction_alert(
                        profile,
                        auc,
                        sc,
                        is_ending_soon=True,
                        ai_note=dec.reason if dec else None,
                        is_super_hot=is_hot,
                        super_hot_pitch=dec.super_hot_pitch if is_hot else None,
                    )
                    if msg_id:
                        auc.discord_message_id = msg_id

            expired = list(
                db.scalars(
                    select(Listing).where(
                        Listing.profile_id == profile.id,
                        Listing.is_auction.is_(True),
                        Listing.status == "active",
                        Listing.ends_at.is_not(None),
                        Listing.ends_at < (now - timedelta(minutes=10)),
                    )
                )
            )
            for exp in expired:
                exp.status = "removed_or_sold"
                exp.removed_at = exp.ends_at or now
                updated_count += 1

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

        profile.last_scanned_at = now
        db.flush()
        refresh_db_medians(db, profile.id)

        if is_baseline:
            ref_price, ref_source = resolve_reference_price(db, profile)
            if ref_price is not None and not is_wishlist_profile:
                for listing in db.scalars(select(Listing).where(Listing.profile_id == profile.id)):
                    sp = listing.effective_price if (listing.is_auction and listing.effective_price is not None) else listing.price
                    re_score = calculate_deal_score(
                        price=sp,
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
                    "Baseline-Scan fuer '%s' abgeschlossen (%d Inserate gespeichert; Alerts ab naechstem Lauf).",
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

    extra_note = f" | ausland_skip={foreign_skipped}" if foreign_skipped else ""
    logger.info(
        "Scan abgeschlossen | Profil #%d '%s' (%s) | status=%s | found=%d new=%d updated=%d%s | %dms",
        profile.id,
        profile.name,
        profile.platform,
        log_entry.status,
        found_count,
        new_count,
        updated_count,
        extra_note,
        duration_ms,
    )
    return log_entry


def run_once(force: bool = False, profile_id: int | None = None) -> list[ScanLog]:
    init_db()
    settings = get_settings()
    notifier = DiscordNotifier()
    gatekeeper = AIGatekeeper()
    now = utcnow()
    logs: list[ScanLog] = []
    query_cache: dict[tuple, ScanResult] = {}

    if gatekeeper.is_active:
        logger.info(
            "KI-Gatekeeper + SUPER-HOT (-> TOP_DEALS) + Wishlist-Sniper (-> SUPER_HOT) aktiv (Modell: %s).",
            settings.gemini_model,
        )
    else:
        logger.info("KI-Gatekeeper inaktiv (kein GEMINI_API_KEY gesetzt - lokale Filter laufen weiter).")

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
                continue
            log_entry = scan_profile(db, profile, notifier, gatekeeper, query_cache)
            logs.append(log_entry)

    return logs


def main() -> None:
    configure_logging()
    parser = argparse.ArgumentParser(description="Deal-Radar zustandsloser Scan-Worker")
    parser.add_argument("--run-once", action="store_true", default=True)
    parser.add_argument("--force", action="store_true")
    parser.add_argument("--profile-id", type=int, default=None)
    args = parser.parse_args()

    logs = run_once(force=args.force, profile_id=args.profile_id)
    logger.info("Worker-Lauf beendet. %d Profil(e) gescannt.", len(logs))


if __name__ == "__main__":
    main()
