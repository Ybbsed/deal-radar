from __future__ import annotations

import json
import logging
from pathlib import Path
from statistics import mean, median

from fastapi import Depends, FastAPI, Form, HTTPException, Query, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.templating import Jinja2Templates
from sqlalchemy import desc, select
from sqlalchemy.orm import Session, selectinload

from app.archive import load_archive_period
from app.config import configure_logging, get_settings
from app.database import get_db, init_db
from app.models import ArchiveFile, Listing, ReferencePrice, ScanLog, SearchProfile
from app.worker import run_once

configure_logging()
logger = logging.getLogger(__name__)

TEMPLATES_DIR = Path(__file__).resolve().parent / "templates"
templates = Jinja2Templates(directory=str(TEMPLATES_DIR))

app = FastAPI(title="AT-Deal-Radar Dashboard", version="0.2.0")

# Sprechende Tab-Labels fuer die Schnellauswahl im Live-Deals Feed
CATEGORY_LABELS: dict[str, str] = {
    "all": "Alle",
    "pokemon_tech": "Pokémon: Spiele & Technik",
    "pokemon": "Pokémon: Spielzeug & Rest",
    "gaming": "Gaming",
    "tech": "Tech / PC",
    "books": "Bücher & Manga",
    "bluray": "Blu-ray",
    "sonstiges": "Sonstiges",
}

CATEGORY_TAB_ORDER: tuple[str, ...] = (
    "all",
    "pokemon_tech",
    "pokemon",
    "gaming",
    "tech",
    "books",
    "bluray",
    "sonstiges",
)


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


def _build_category_tabs(db_categories: set[str]) -> list[dict[str, str]]:
    ordered: list[str] = ["all"]
    for key in CATEGORY_TAB_ORDER:
        if key != "all" and key in db_categories:
            ordered.append(key)
    for extra in sorted(db_categories):
        if extra not in ordered:
            ordered.append(extra)
    return [{"key": k, "label": CATEGORY_LABELS.get(k, k.capitalize())} for k in ordered]


# ------------------------------------------------------------------
# View 1: Live-Deals (Feed)
# ------------------------------------------------------------------
@app.get("/", response_class=HTMLResponse)
def live_deals_view(
    request: Request,
    category: str = Query(default="all"),
    platform: str = Query(default="all"),
    status: str = Query(default="active"),
    min_score: str | None = Query(default=None),
    min_price: str | None = Query(default=None),
    max_price: str | None = Query(default=None),
    db: Session = Depends(get_db),
):
    stmt = (
        select(Listing)
        .join(SearchProfile, Listing.profile_id == SearchProfile.id)
        .options(selectinload(Listing.profile))
    )

    if category and category != "all":
        stmt = stmt.where(SearchProfile.category == category)
    if platform and platform != "all":
        stmt = stmt.where(Listing.platform == platform)
    if status and status != "all":
        stmt = stmt.where(Listing.status == status)

    min_score_i = _parse_int(min_score)
    min_price_f = _parse_float(min_price)
    max_price_f = _parse_float(max_price)

    if min_score_i is not None:
        stmt = stmt.where(Listing.deal_score >= min_score_i)
    if min_price_f is not None:
        stmt = stmt.where(Listing.price >= min_price_f)
    if max_price_f is not None:
        stmt = stmt.where(Listing.price <= max_price_f)

    listings = list(
        db.scalars(stmt.order_by(desc(Listing.deal_score), desc(Listing.first_seen_at)).limit(150))
    )

    db_categories = set(db.scalars(select(SearchProfile.category)))
    category_tabs = _build_category_tabs(db_categories)
    platforms = sorted(set(db.scalars(select(SearchProfile.platform))))

    settings = get_settings()
    return templates.TemplateResponse(
        request=request,
        name="deals.html",
        context={
            "active_nav": "deals",
            "listings": listings,
            "categories": [t["key"] for t in category_tabs if t["key"] != "all"],
            "category_tabs": category_tabs,
            "category_labels": CATEGORY_LABELS,
            "platforms": platforms,
            "filters": {
                "category": category,
                "platform": platform,
                "status": status,
                "min_score": min_score or "",
                "min_price": min_price or "",
                "max_price": max_price or "",
            },
            "db_mode": "SQLite (Lokal)" if settings.is_sqlite else "PostgreSQL (Cloud)",
        },
    )


@app.post("/api/listings/{listing_id}/status", response_class=HTMLResponse)
def update_listing_status(
    request: Request,
    listing_id: int,
    new_status: str = Form(...),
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

    return templates.TemplateResponse(
        request=request,
        name="partials/deal_card.html",
        context={"item": listing},
    )


# ------------------------------------------------------------------
# View 2: Markt & Verkaufte Deals (Sold-Tracker + Archiv On-Demand)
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

    return templates.TemplateResponse(
        request=request,
        name="market.html",
        context={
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
        },
    )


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
# View 3: Preis-Historie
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
    return templates.TemplateResponse(
        request=request,
        name="history.html",
        context={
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
        },
    )


# ------------------------------------------------------------------
# View 4: Watchlists & System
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
            .limit(40)
        )
    )
    settings = get_settings()
    return templates.TemplateResponse(
        request=request,
        name="watchlists.html",
        context={
            "active_nav": "watchlists",
            "profiles": profiles,
            "logs": logs,
            "msg": msg,
            "has_gdrive": settings.has_gdrive_credentials,
            "archive_after_days": settings.archive_after_days,
            "db_mode": "SQLite (Lokal)" if settings.is_sqlite else "PostgreSQL (Cloud)",
        },
    )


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
        url=f"/watchlists?msg=Test-Scan+abgeschlossen+({len(logs)}+Profile+gescannt)",
        status_code=303,
    )
