from __future__ import annotations

import json
import logging
from datetime import datetime, timezone
from pathlib import Path
from statistics import mean, median

from fastapi import Depends, FastAPI, Form, HTTPException, Query, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.templating import Jinja2Templates
from sqlalchemy import asc, desc, func, or_, select
from sqlalchemy.orm import Session, selectinload

from app.adapters import (
    AUCTION_PLATFORMS,
    JAPAN_CATEGORIES,
    JAPAN_PLATFORMS,
    get_jpy_per_eur_rate,
    parse_japan_listing_meta,
)
from app.archive import load_archive_period
from app.config import configure_logging, get_settings
from app.database import get_db, init_db
from app.models import ArchiveFile, Listing, ReferencePrice, ScanLog, SearchProfile
from app.worker import run_once

configure_logging()
logger = logging.getLogger(__name__)

TEMPLATES_DIR = Path(__file__).resolve().parent / "templates"
templates = Jinja2Templates(directory=str(TEMPLATES_DIR))

app = FastAPI(title="Deal-Radar", version="0.6.0")

CATEGORY_LABELS: dict[str, str] = {
    "all": "Alle",
    "pokemon_tech": "Pokémon Tech",
    "pokemon": "Pokémon",
    "gaming": "Gaming",
    "homeserver": "Home-Server",
    "tech": "PC-Upgrades",
    "books": "Bücher & Manga",
    "bluray": "Blu-ray",
    "sonstiges": "Sonstiges",
    "auctions": "Auktionen",
    "japan_consoles": "Consoles",
    "japan_games": "Games",
    "japan_tech": "Tech",
    "japan_club_nintendo": "Club Nintendo",
    "japan_exclusives": "Exclusives",
}

CATEGORY_TAB_ORDER: tuple[str, ...] = (
    "all",
    "pokemon_tech",
    "pokemon",
    "gaming",
    "homeserver",
    "tech",
    "books",
    "bluray",
    "sonstiges",
)

JAPAN_TAB_ORDER: tuple[str, ...] = (
    "all",
    "japan_consoles",
    "japan_exclusives",
    "japan_club_nintendo",
    "japan_games",
    "japan_tech",
)

AUCTION_PLATFORM_LABELS: dict[str, str] = {
    "aurena": "Aurena",
    "karner_dechow": "Karner & Dechow",
    "dorotheum": "Dorotheum",
    "justiz_auktion": "Justiz (0%)",
    "zoll_auktion": "Zoll (0%)",
}


def _format_time_left(ends_at: datetime | None) -> dict[str, str | int | None]:
    if ends_at is None:
        return {"label": "Offen", "urgency": "none", "minutes": None}
    now = datetime.now(timezone.utc)
    end_utc = ends_at if ends_at.tzinfo else ends_at.replace(tzinfo=timezone.utc)
    mins = int((end_utc - now).total_seconds() // 60)
    if mins <= 0:
        return {"label": "Beendet", "urgency": "ended", "minutes": mins}
    if mins < 60:
        return {"label": f"{mins}m", "urgency": "hot", "minutes": mins}
    hours, rem_m = divmod(mins, 60)
    if hours < 2:
        return {"label": f"{hours}h {rem_m:02d}m", "urgency": "hot", "minutes": mins}
    if hours < 24:
        return {"label": f"{hours}h {rem_m:02d}m", "urgency": "soon", "minutes": mins}
    days, rem_h = divmod(hours, 24)
    return {"label": f"{days}T {rem_h}h", "urgency": "normal", "minutes": mins}


def _format_age(dt: datetime | None) -> str:
    if dt is None:
        return ""
    now = datetime.now(timezone.utc)
    dt_utc = dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
    secs = max(0, int((now - dt_utc).total_seconds()))
    mins = secs // 60
    if mins < 2:
        return "gerade eben"
    if mins < 60:
        return f"vor {mins}m"
    hours = mins // 60
    if hours < 24:
        return f"vor {hours}h"
    days = hours // 24
    if days < 14:
        return f"vor {days}T"
    return dt_utc.strftime("%d.%m.")


templates.env.globals["format_time_left"] = _format_time_left
templates.env.globals["format_age"] = _format_age
templates.env.globals["auction_platform_labels"] = AUCTION_PLATFORM_LABELS
templates.env.globals["category_labels"] = CATEGORY_LABELS
templates.env.globals["japan_meta"] = parse_japan_listing_meta


@app.on_event("startup")
def _on_startup() -> None:
    init_db()


def _parse_float(val: str | None) -> float | None:
    if val is None or not str(val).strip():
        return None
    try:
        return float(str(val).replace(",", ".").strip())
    except ValueError:
        return None


def _parse_int(val: str | None) -> int | None:
    if val is None or not str(val).strip():
        return None
    try:
        return int(str(val).strip())
    except ValueError:
        return None


def _base_nav_context(db: Session) -> dict:
    settings = get_settings()
    active_auctions = (
        db.scalar(
            select(func.count(Listing.id))
            .join(SearchProfile, Listing.profile_id == SearchProfile.id)
            .where(
                Listing.is_auction.is_(True),
                SearchProfile.category.not_in(JAPAN_CATEGORIES),
                Listing.status.in_(["active", "saved"]),
            )
        )
        or 0
    )
    active_japan = (
        db.scalar(
            select(func.count(Listing.id))
            .join(SearchProfile, Listing.profile_id == SearchProfile.id)
            .where(
                or_(
                    SearchProfile.category.in_(JAPAN_CATEGORIES),
                    Listing.platform.in_(JAPAN_PLATFORMS),
                ),
                Listing.status.in_(["active", "saved"]),
            )
        )
        or 0
    )
    return {
        "db_mode": "SQLite" if settings.is_sqlite else "Neon Postgres",
        "has_ai": settings.has_ai_gatekeeper,
        "ai_model": settings.gemini_model,
        "nav_auction_count": int(active_auctions),
        "nav_japan_count": int(active_japan),
    }


def _build_category_tabs(
    db_categories: set[str], counts_by_cat: dict[str, int]
) -> list[dict[str, str | int]]:
    excluded_cats = {"auctions", *JAPAN_CATEGORIES}
    ordered: list[str] = ["all"]
    for key in CATEGORY_TAB_ORDER:
        if key != "all" and key in db_categories and key not in excluded_cats:
            ordered.append(key)
    for extra in sorted(db_categories):
        if extra not in ordered and extra not in excluded_cats:
            ordered.append(extra)
    total_all = sum(cnt for cat, cnt in counts_by_cat.items() if cat not in excluded_cats)
    return [
        {
            "key": k,
            "label": CATEGORY_LABELS.get(k, k.capitalize()),
            "count": total_all if k == "all" else counts_by_cat.get(k, 0),
        }
        for k in ordered
    ]


# ------------------------------------------------------------------
# View 1: Live-Deals (AT/EU Kleinanzeigen: Willhaben & Vinted)
# ------------------------------------------------------------------
@app.get("/", response_class=HTMLResponse)
def live_deals_view(
    request: Request,
    category: str = Query(default="all"),
    platform: str = Query(default="all"),
    status: str = Query(default="active"),
    sort_by: str = Query(default="score"),
    q: str = Query(default=""),
    min_score: str | None = Query(default=None),
    min_price: str | None = Query(default=None),
    max_price: str | None = Query(default=None),
    view_mode: str = Query(default="grid"),
    db: Session = Depends(get_db),
):
    stmt = (
        select(Listing)
        .join(SearchProfile, Listing.profile_id == SearchProfile.id)
        .options(selectinload(Listing.profile))
        .where(
            Listing.is_auction.is_(False),
            SearchProfile.category.not_in(JAPAN_CATEGORIES),
            Listing.platform.not_in(JAPAN_PLATFORMS),
        )
    )

    if category and category != "all":
        stmt = stmt.where(SearchProfile.category == category)
    if platform and platform != "all":
        stmt = stmt.where(Listing.platform == platform)
    if status and status != "all":
        stmt = stmt.where(Listing.status == status)
    if q and q.strip():
        like = f"%{q.strip()}%"
        stmt = stmt.where(
            or_(
                Listing.title.ilike(like),
                Listing.description_short.ilike(like),
                Listing.location.ilike(like),
            )
        )

    min_score_i = _parse_int(min_score)
    min_price_f = _parse_float(min_price)
    max_price_f = _parse_float(max_price)

    if min_score_i is not None:
        stmt = stmt.where(Listing.deal_score >= min_score_i)
    if min_price_f is not None:
        stmt = stmt.where(Listing.price >= min_price_f)
    if max_price_f is not None:
        stmt = stmt.where(Listing.price <= max_price_f)

    if sort_by == "newest":
        stmt = stmt.order_by(desc(Listing.first_seen_at), desc(Listing.deal_score))
    elif sort_by == "price_asc":
        stmt = stmt.order_by(asc(Listing.price), desc(Listing.deal_score))
    else:
        stmt = stmt.order_by(desc(Listing.deal_score), desc(Listing.first_seen_at))

    listings = list(db.scalars(stmt.limit(150)))

    count_stmt = (
        select(SearchProfile.category, func.count(Listing.id))
        .join(Listing, Listing.profile_id == SearchProfile.id)
        .where(
            Listing.is_auction.is_(False),
            SearchProfile.category.not_in(JAPAN_CATEGORIES),
            Listing.platform.not_in(JAPAN_PLATFORMS),
        )
        .group_by(SearchProfile.category)
    )
    if status and status != "all":
        count_stmt = count_stmt.where(Listing.status == status)
    counts_by_cat = {cat: int(cnt) for cat, cnt in db.execute(count_stmt).all()}

    db_categories = set(
        db.scalars(
            select(SearchProfile.category).where(
                SearchProfile.category.not_in({"auctions", *JAPAN_CATEGORIES})
            )
        )
    )
    category_tabs = _build_category_tabs(db_categories, counts_by_cat)
    platforms = sorted(
        p
        for p in set(db.scalars(select(SearchProfile.platform)))
        if p not in AUCTION_PLATFORMS and p not in JAPAN_PLATFORMS
    )

    mode = "list" if view_mode == "list" else "grid"
    ctx = {
        **_base_nav_context(db),
        "active_nav": "deals",
        "listings": listings,
        "categories": [t["key"] for t in category_tabs if t["key"] != "all"],
        "category_tabs": category_tabs,
        "platforms": platforms,
        "view_mode": mode,
        "filters": {
            "category": category,
            "platform": platform,
            "status": status,
            "sort_by": sort_by,
            "q": q,
            "min_score": min_score or "",
            "min_price": min_price or "",
            "max_price": max_price or "",
        },
    }
    return templates.TemplateResponse(request=request, name="deals.html", context=ctx)


# ------------------------------------------------------------------
# View 2: Japan Import Radar (ZenMarket: Yahoo! Auctions, Mercari, Flea)
# ------------------------------------------------------------------
@app.get("/japan", response_class=HTMLResponse)
def japan_view(
    request: Request,
    category: str = Query(default="all"),
    marketplace: str = Query(default="all"),
    system_q: str = Query(default="all"),
    status: str = Query(default="active"),
    sort_by: str = Query(default="newest"),
    q: str = Query(default=""),
    max_bundle_eur: str | None = Query(default=None),
    db: Session = Depends(get_db),
):
    stmt = (
        select(Listing)
        .join(SearchProfile, Listing.profile_id == SearchProfile.id)
        .options(selectinload(Listing.profile))
        .where(
            or_(
                SearchProfile.category.in_(JAPAN_CATEGORIES),
                Listing.platform.in_(JAPAN_PLATFORMS),
            )
        )
    )

    if category and category != "all":
        stmt = stmt.where(SearchProfile.category == category)
    if status and status != "all":
        stmt = stmt.where(Listing.status == status)
    if marketplace == "yahoo":
        stmt = stmt.where(Listing.location.ilike("%Yahoo! Auctions%"))
    elif marketplace == "mercari":
        stmt = stmt.where(Listing.location.ilike("%Mercari%"))
    elif marketplace == "flea":
        stmt = stmt.where(Listing.location.ilike("%Flea%"))

    if q and q.strip():
        like = f"%{q.strip()}%"
        stmt = stmt.where(
            or_(
                Listing.title.ilike(like),
                Listing.description_short.ilike(like),
                Listing.location.ilike(like),
            )
        )

    max_b = _parse_float(max_bundle_eur)
    if max_b is not None:
        stmt = stmt.where(func.coalesce(Listing.effective_price, Listing.price) <= max_b)

    if sort_by == "bundle_asc":
        stmt = stmt.order_by(
            asc(func.coalesce(Listing.effective_price, Listing.price)), desc(Listing.first_seen_at)
        )
    elif sort_by == "score":
        stmt = stmt.order_by(desc(Listing.deal_score), desc(Listing.first_seen_at))
    elif sort_by == "ending_soon":
        stmt = stmt.order_by(Listing.ends_at.is_(None), asc(Listing.ends_at), desc(Listing.first_seen_at))
    else:
        stmt = stmt.order_by(desc(Listing.first_seen_at), desc(Listing.deal_score))

    raw_listings = list(db.scalars(stmt.limit(180)))

    # Optionaler System-Filter (3ds, ds_gba, gamecube, vita, club_nintendo)
    if system_q and system_q != "all":
        sys_map = {
            "3ds": "3DS / 2DS",
            "ds_gba": ("DS / DSi", "GameBoy / GBA"),
            "gamecube": "GameCube",
            "vita": "PS Vita",
            "club_nintendo": "Club Nintendo",
        }
        target_sys = sys_map.get(system_q)
        if target_sys:
            filtered = []
            for item in raw_listings:
                meta = parse_japan_listing_meta(item)
                if isinstance(target_sys, tuple):
                    if meta["system"] in target_sys:
                        filtered.append(item)
                elif meta["system"] == target_sys:
                    filtered.append(item)
            listings = filtered
        else:
            listings = raw_listings
    else:
        listings = raw_listings

    # Sub-Tab Zaehler
    cnt_stmt = (
        select(SearchProfile.category, func.count(Listing.id))
        .join(Listing, Listing.profile_id == SearchProfile.id)
        .where(SearchProfile.category.in_(JAPAN_CATEGORIES))
        .group_by(SearchProfile.category)
    )
    if status and status != "all":
        cnt_stmt = cnt_stmt.where(Listing.status == status)
    counts_by_cat = {cat: int(cnt) for cat, cnt in db.execute(cnt_stmt).all()}
    total_jp = sum(counts_by_cat.values())

    japan_tabs = [
        {
            "key": k,
            "label": CATEGORY_LABELS.get(k, k),
            "count": total_jp if k == "all" else counts_by_cat.get(k, 0),
        }
        for k in JAPAN_TAB_ORDER
    ]

    ctx = {
        **_base_nav_context(db),
        "active_nav": "japan",
        "listings": listings[:150],
        "japan_tabs": japan_tabs,
        "jpy_rate": get_jpy_per_eur_rate(),
        "filters": {
            "category": category,
            "marketplace": marketplace,
            "system_q": system_q,
            "status": status,
            "sort_by": sort_by,
            "q": q,
            "max_bundle_eur": max_bundle_eur or "",
        },
    }
    return templates.TemplateResponse(request=request, name="japan.html", context=ctx)


# ------------------------------------------------------------------
# View 3: Auktionen & Liquidierungen (AT / DE)
# ------------------------------------------------------------------
@app.get("/auctions", response_class=HTMLResponse)
def auctions_view(
    request: Request,
    platform: str = Query(default="all"),
    status: str = Query(default="active"),
    sort_by: str = Query(default="ending_soon"),
    location_q: str = Query(default=""),
    max_effective_price: str | None = Query(default=None),
    only_zero_fee: str | None = Query(default=None),
    db: Session = Depends(get_db),
):
    stmt = (
        select(Listing)
        .join(SearchProfile, Listing.profile_id == SearchProfile.id)
        .options(selectinload(Listing.profile))
        .where(
            or_(Listing.is_auction.is_(True), SearchProfile.category == "auctions"),
            SearchProfile.category.not_in(JAPAN_CATEGORIES),
            Listing.platform.not_in(JAPAN_PLATFORMS),
        )
    )

    if platform and platform != "all":
        stmt = stmt.where(Listing.platform == platform)
    if status and status != "all":
        stmt = stmt.where(Listing.status == status)
    if location_q and location_q.strip():
        like = f"%{location_q.strip()}%"
        stmt = stmt.where(or_(Listing.location.ilike(like), Listing.title.ilike(like)))

    max_eff = _parse_float(max_effective_price)
    if max_eff is not None:
        stmt = stmt.where(func.coalesce(Listing.effective_price, Listing.price) <= max_eff)

    if only_zero_fee == "1":
        stmt = stmt.where(
            func.coalesce(Listing.buyer_premium_pct, 0.0) == 0.0,
            func.coalesce(Listing.vat_pct, 0.0) == 0.0,
        )

    if sort_by == "lowest_effective":
        stmt = stmt.order_by(
            asc(func.coalesce(Listing.effective_price, Listing.price)), desc(Listing.first_seen_at)
        )
    elif sort_by == "highest_score":
        stmt = stmt.order_by(desc(Listing.deal_score), desc(Listing.first_seen_at))
    elif sort_by == "newest":
        stmt = stmt.order_by(desc(Listing.first_seen_at))
    else:
        stmt = stmt.order_by(Listing.ends_at.is_(None), asc(Listing.ends_at), desc(Listing.deal_score))

    listings = list(db.scalars(stmt.limit(150)))

    hot_count = 0
    zero_fee_count = 0
    for item in listings:
        t_info = _format_time_left(item.ends_at)
        if t_info["urgency"] == "hot":
            hot_count += 1
        if (item.buyer_premium_pct or 0.0) == 0.0 and (item.vat_pct or 0.0) == 0.0:
            zero_fee_count += 1

    auction_platforms = sorted(
        set(AUCTION_PLATFORMS)
        | set(db.scalars(select(SearchProfile.platform).where(SearchProfile.category == "auctions")))
    )

    settings = get_settings()
    ctx = {
        **_base_nav_context(db),
        "active_nav": "auctions",
        "listings": listings,
        "auction_platforms": auction_platforms,
        "total_count": len(listings),
        "hot_count": hot_count,
        "zero_fee_count": zero_fee_count,
        "alert_window_min": settings.auction_alert_minutes_before_end,
        "filters": {
            "platform": platform,
            "status": status,
            "sort_by": sort_by,
            "location_q": location_q,
            "max_effective_price": max_effective_price or "",
            "only_zero_fee": only_zero_fee or "",
        },
    }
    return templates.TemplateResponse(request=request, name="auctions.html", context=ctx)


@app.post("/api/listings/{listing_id}/status", response_class=HTMLResponse)
def update_listing_status(
    request: Request,
    listing_id: int,
    new_status: str = Form(...),
    card_type: str = Form("deal"),
    db: Session = Depends(get_db),
):
    if new_status not in ("active", "saved", "dismissed"):
        raise HTTPException(status_code=400, detail="Ungültiger Status")

    listing = db.scalar(
        select(Listing).options(selectinload(Listing.profile)).where(Listing.id == listing_id)
    )
    if listing is None:
        raise HTTPException(status_code=404, detail="Inserat nicht gefunden")

    listing.status = new_status
    db.commit()
    db.refresh(listing)

    template_map = {
        "auction": "partials/auction_card.html",
        "japan": "partials/japan_card.html",
        "deal_row": "partials/deal_row.html",
        "deal": "partials/deal_card.html",
    }
    return templates.TemplateResponse(
        request=request,
        name=template_map.get(card_type, "partials/deal_card.html"),
        context={"item": listing},
    )


# ------------------------------------------------------------------
# View 4: Markt & Verkaufte Deals
# ------------------------------------------------------------------
@app.get("/market", response_class=HTMLResponse)
def market_view(
    request: Request,
    category: str = Query(default="all"),
    db: Session = Depends(get_db),
):
    sold_stmt = (
        select(Listing)
        .join(SearchProfile, Listing.profile_id == SearchProfile.id)
        .options(selectinload(Listing.profile))
        .where(Listing.status == "removed_or_sold")
    )
    active_stmt = (
        select(Listing.price)
        .join(SearchProfile, Listing.profile_id == SearchProfile.id)
        .where(Listing.status.in_(["active", "saved"]))
    )

    if category and category != "all":
        sold_stmt = sold_stmt.where(SearchProfile.category == category)
        active_stmt = active_stmt.where(SearchProfile.category == category)

    sold_listings = list(db.scalars(sold_stmt.order_by(desc(Listing.removed_at)).limit(100)))
    active_prices = list(db.scalars(active_stmt))
    sold_prices = [x.price for x in sold_listings if x.price > 0]
    online_mins = [x.time_online_minutes for x in sold_listings if x.time_online_minutes is not None]

    avg_time_to_sell = round(mean(online_mins), 1) if online_mins else None
    median_active = round(median(active_prices), 2) if active_prices else None
    median_sold = round(median(sold_prices), 2) if sold_prices else None

    fastest_sold = sorted(
        [x for x in sold_listings if x.time_online_minutes is not None],
        key=lambda x: x.time_online_minutes or 999999,
    )[:10]

    archives = list(db.scalars(select(ArchiveFile).order_by(desc(ArchiveFile.period))))
    categories = sorted(set(db.scalars(select(SearchProfile.category))))
    ref_prices = list(
        db.scalars(
            select(ReferencePrice)
            .options(selectinload(ReferencePrice.profile))
            .order_by(ReferencePrice.profile_id, ReferencePrice.source)
        )
    )

    ctx = {
        **_base_nav_context(db),
        "active_nav": "market",
        "selected_category": category,
        "categories": categories,
        "sold_listings": sold_listings,
        "fastest_sold": fastest_sold,
        "avg_time_to_sell": avg_time_to_sell,
        "median_active": median_active,
        "median_sold": median_sold,
        "sold_count": len(sold_listings),
        "archives": archives,
        "ref_prices": ref_prices,
    }
    return templates.TemplateResponse(request=request, name="market.html", context=ctx)


@app.get("/api/archive/load", response_class=HTMLResponse)
def load_archive_partial(
    request: Request,
    period: str = Query(...),
    db: Session = Depends(get_db),
):
    error_msg = None
    manifest = None
    rows: list[dict] = []
    source_label = ""
    avg_tts = None
    med_price = None

    try:
        manifest, rows, source_label = load_archive_period(db, period)
        if manifest is None:
            error_msg = f"Kein Archiv-Manifest für Zeitraum '{period}' gefunden."
        else:
            prices = [r["price"] for r in rows if r.get("price", 0) > 0]
            tts_vals = [r["time_online_minutes"] for r in rows if r.get("time_online_minutes") is not None]
            med_price = round(median(prices), 2) if prices else None
            avg_tts = round(mean(tts_vals), 1) if tts_vals else None
    except Exception as exc:
        logger.warning("Archiv-Laden fehlgeschlagen fuer %s: %s", period, exc)
        error_msg = f"Archiv konnte nicht geladen werden: {exc}"

    return templates.TemplateResponse(
        request=request,
        name="partials/archive_table.html",
        context={
            "period": period,
            "manifest": manifest,
            "rows": rows,
            "source_label": source_label,
            "error_msg": error_msg,
            "avg_tts": avg_tts,
            "med_price": med_price,
        },
    )


# ------------------------------------------------------------------
# View 5: Preis-Historie
# ------------------------------------------------------------------
@app.get("/history", response_class=HTMLResponse)
def price_history_view(
    request: Request,
    category: str = Query(default="all"),
    listing_id: int | None = Query(default=None),
    db: Session = Depends(get_db),
):
    stmt = (
        select(Listing)
        .join(SearchProfile, Listing.profile_id == SearchProfile.id)
        .options(selectinload(Listing.profile), selectinload(Listing.price_history))
    )
    if category and category != "all":
        stmt = stmt.where(SearchProfile.category == category)

    listings = list(db.scalars(stmt.order_by(desc(Listing.last_seen_at)).limit(100)))
    changed_listings = [l for l in listings if len(l.price_history) >= 2 or l.previous_price is not None]
    selected_listing = None
    if listing_id is not None:
        selected_listing = next((l for l in listings if l.id == listing_id), None)
    if selected_listing is None:
        selected_listing = changed_listings[0] if changed_listings else (listings[0] if listings else None)

    chart_labels: list[str] = []
    chart_prices: list[float] = []
    if selected_listing:
        for ph in selected_listing.price_history:
            chart_labels.append(ph.recorded_at.strftime("%d.%m %H:%M") if ph.recorded_at else "")
            chart_prices.append(ph.price)

    cat_points: dict[str, list[float]] = {}
    for l in listings:
        for ph in l.price_history:
            day = ph.recorded_at.strftime("%Y-%m-%d") if ph.recorded_at else "unknown"
            cat_points.setdefault(day, []).append(ph.price)

    cat_labels = sorted(cat_points.keys())
    cat_medians = [round(median(cat_points[d]), 2) for d in cat_labels]

    categories = sorted(set(db.scalars(select(SearchProfile.category))))
    ctx = {
        **_base_nav_context(db),
        "active_nav": "history",
        "categories": categories,
        "selected_category": category,
        "listings": listings,
        "changed_listings": changed_listings,
        "selected_listing": selected_listing,
        "chart_labels_json": json.dumps(chart_labels),
        "chart_prices_json": json.dumps(chart_prices),
        "cat_labels_json": json.dumps(cat_labels),
        "cat_medians_json": json.dumps(cat_medians),
    }
    return templates.TemplateResponse(request=request, name="history.html", context=ctx)


# ------------------------------------------------------------------
# View 6: Watchlists & System
# ------------------------------------------------------------------
@app.get("/watchlists", response_class=HTMLResponse)
def watchlists_view(
    request: Request,
    msg: str | None = Query(default=None),
    db: Session = Depends(get_db),
):
    profiles = list(db.scalars(select(SearchProfile).order_by(SearchProfile.id)))
    logs = list(
        db.scalars(
            select(ScanLog)
            .options(selectinload(ScanLog.profile))
            .order_by(desc(ScanLog.created_at))
            .limit(50)
        )
    )
    settings = get_settings()
    active_count = sum(1 for p in profiles if p.is_active)
    ctx = {
        **_base_nav_context(db),
        "active_nav": "watchlists",
        "profiles": profiles,
        "active_profile_count": active_count,
        "logs": logs,
        "msg": msg,
        "has_gdrive": settings.has_gdrive_credentials,
        "archive_after_days": settings.archive_after_days,
    }
    return templates.TemplateResponse(request=request, name="watchlists.html", context=ctx)


@app.post("/watchlists/create")
def create_watchlist(
    name: str = Form(...),
    category: str = Form("sonstiges"),
    platform: str = Form("willhaben"),
    keywords: str = Form(""),
    query_url: str = Form(""),
    exclude_keywords: str = Form("defekt, suche, tausch, verpackung, leer, bastler"),
    min_price: str = Form(""),
    max_price: str = Form(""),
    target_price: str = Form(""),
    reference_source: str = Form("db_median"),
    geizhals_url: str = Form(""),
    scan_interval_min: int = Form(15),
    discord_webhook_env_key: str = Form(""),
    min_score_for_alert: int = Form(70),
    db: Session = Depends(get_db),
):
    excludes = [x.strip() for x in exclude_keywords.split(",") if x.strip()]
    profile = SearchProfile(
        name=name.strip(),
        category=category.strip().lower() or "sonstiges",
        platform=platform.strip().lower() or "willhaben",
        keywords=keywords.strip() or None,
        query_url=query_url.strip() or None,
        exclude_keywords=excludes,
        min_price=_parse_float(min_price),
        max_price=_parse_float(max_price),
        target_price=_parse_float(target_price),
        reference_source=reference_source.strip().lower() or "db_median",
        geizhals_url=geizhals_url.strip() or None,
        scan_interval_min=max(5, int(scan_interval_min)),
        is_active=True,
        discord_webhook_env_key=discord_webhook_env_key.strip() or None,
        min_score_for_alert=max(0, min(100, int(min_score_for_alert))),
    )
    db.add(profile)
    db.commit()
    return RedirectResponse(url="/watchlists?msg=Suchprofil+angelegt", status_code=303)


@app.post("/watchlists/{profile_id}/update_url")
def update_watchlist_url(
    profile_id: int,
    query_url: str = Form(""),
    db: Session = Depends(get_db),
):
    profile = db.get(SearchProfile, profile_id)
    if profile is None:
        raise HTTPException(status_code=404, detail="Suchprofil nicht gefunden")
    profile.query_url = query_url.strip() or None
    db.commit()
    return RedirectResponse(url="/watchlists?msg=Such-URL+gespeichert", status_code=303)


@app.post("/watchlists/{profile_id}/toggle")
def toggle_watchlist(profile_id: int, db: Session = Depends(get_db)):
    profile = db.get(SearchProfile, profile_id)
    if profile is None:
        raise HTTPException(status_code=404, detail="Suchprofil nicht gefunden")
    profile.is_active = not profile.is_active
    db.commit()
    return RedirectResponse(url="/watchlists?msg=Status+aktualisiert", status_code=303)


@app.post("/watchlists/{profile_id}/delete")
def delete_watchlist(profile_id: int, db: Session = Depends(get_db)):
    profile = db.get(SearchProfile, profile_id)
    if profile is not None:
        db.delete(profile)
        db.commit()
    return RedirectResponse(url="/watchlists?msg=Suchprofil+geloescht", status_code=303)


@app.post("/api/scan/run")
def trigger_manual_scan(profile_id: str = Form("")):
    pid = _parse_int(profile_id)
    logs = run_once(force=True, profile_id=pid)
    return RedirectResponse(
        url=f"/watchlists?msg=Scan+abgeschlossen+({len(logs)}+Profile+gescannt)",
        status_code=303,
    )
