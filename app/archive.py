from __future__ import annotations

import argparse
import csv
import gzip
import io
import json
import logging
import os
from collections import defaultdict
from datetime import timedelta, timezone
from pathlib import Path
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.config import configure_logging, get_settings
from app.database import SessionLocal, init_db
from app.models import ArchiveFile, Listing, SearchProfile, utcnow
from app.scoring import refresh_db_medians

logger = logging.getLogger(__name__)

CSV_COLUMNS = [
    "listing_id",
    "profile_id",
    "profile_name",
    "category",
    "platform",
    "external_id",
    "title",
    "description_short",
    "price",
    "previous_price",
    "currency",
    "location",
    "condition",
    "shipping_available",
    "url",
    "image_url",
    "deal_score",
    "status",
    "first_seen_at",
    "last_seen_at",
    "removed_at",
    "time_online_minutes",
    "price_history_json",
]


def _has_gdrive_oauth() -> bool:
    """Prueft, ob Ordner-ID und alle 3 OAuth2-Variablen gesetzt sind."""
    return all(
        os.getenv(k)
        for k in (
            "GDRIVE_FOLDER_ID",
            "GDRIVE_CLIENT_ID",
            "GDRIVE_CLIENT_SECRET",
            "GDRIVE_REFRESH_TOKEN",
        )
    )


def _get_gdrive_service():
    """Erstellt einen Google Drive API v3 Client via OAuth2-Refresh-Token."""
    if not _has_gdrive_oauth():
        return None

    from google.oauth2.credentials import Credentials
    from googleapiclient.discovery import build

    creds = Credentials(
        token=None,
        refresh_token=os.environ["GDRIVE_REFRESH_TOKEN"],
        token_uri="https://oauth2.googleapis.com/token",
        client_id=os.environ["GDRIVE_CLIENT_ID"],
        client_secret=os.environ["GDRIVE_CLIENT_SECRET"],
        scopes=["https://www.googleapis.com/auth/drive.file"],
    )
    return build("drive", "v3", credentials=creds, cache_discovery=False)


def _upload_to_gdrive(local_file: Path, filename: str, folder_id: str) -> str:
    """Laedt eine komprimierte Archiv-Datei nach Google Drive hoch und liefert die file_id."""
    from googleapiclient.http import MediaFileUpload

    service = _get_gdrive_service()
    if service is None:
        raise RuntimeError("Google Drive Credentials sind nicht konfiguriert.")

    media = MediaFileUpload(str(local_file), mimetype="application/gzip", resumable=True)
    metadata = {"name": filename, "parents": [folder_id]}
    created = (
        service.files()
        .create(body=metadata, media_body=media, fields="id,name,size")
        .execute()
    )
    file_id = created.get("id")
    if not file_id:
        raise RuntimeError(f"Google Drive Upload lieferte keine file_id fuer {filename}.")
    return str(file_id)


def _download_from_gdrive(gdrive_file_id: str, dest_path: Path) -> Path:
    """Laedt eine Archiv-Datei einmalig per gdrive_file_id in den lokalen Cache herunter."""
    from googleapiclient.http import MediaIoBaseDownload

    service = _get_gdrive_service()
    if service is None:
        raise RuntimeError(
            "Archiv-Datei nicht im lokalen Cache vorhanden und Google Drive Credentials fehlen."
        )

    dest_path.parent.mkdir(parents=True, exist_ok=True)
    request = service.files().get_media(fileId=gdrive_file_id)
    with dest_path.open("wb") as fh:
        downloader = MediaIoBaseDownload(fh, request)
        done = False
        while not done:
            _, done = downloader.next_chunk()
    return dest_path


def _serialize_listing_row(listing: Listing, profile_map: dict[int, SearchProfile]) -> dict[str, Any]:
    prof = profile_map.get(listing.profile_id)
    history = [
        {
            "price": ph.price,
            "recorded_at": ph.recorded_at.isoformat() if ph.recorded_at else None,
        }
        for ph in listing.price_history
    ]
    return {
        "listing_id": listing.id,
        "profile_id": listing.profile_id,
        "profile_name": prof.name if prof else "",
        "category": prof.category if prof else "sonstiges",
        "platform": listing.platform,
        "external_id": listing.external_id,
        "title": listing.title,
        "description_short": listing.description_short or "",
        "price": listing.price,
        "previous_price": listing.previous_price if listing.previous_price is not None else "",
        "currency": listing.currency,
        "location": listing.location or "",
        "condition": listing.condition or "",
        "shipping_available": int(bool(listing.shipping_available)),
        "url": listing.url,
        "image_url": listing.image_url or "",
        "deal_score": listing.deal_score,
        "status": listing.status,
        "first_seen_at": listing.first_seen_at.isoformat() if listing.first_seen_at else "",
        "last_seen_at": listing.last_seen_at.isoformat() if listing.last_seen_at else "",
        "removed_at": listing.removed_at.isoformat() if listing.removed_at else "",
        "time_online_minutes": listing.time_online_minutes if listing.time_online_minutes is not None else "",
        "price_history_json": json.dumps(history, ensure_ascii=False),
    }


def write_monthly_archive_gz(dest_path: Path, rows: list[dict[str, Any]]) -> int:
    """Schreibt Zeilen (oder haengt an bestehendes Monatsarchiv an) als .csv.gz."""
    dest_path.parent.mkdir(parents=True, exist_ok=True)
    existing_rows: list[dict[str, Any]] = []
    if dest_path.exists():
        existing_rows = parse_archive_gz(dest_path, raw_strings=True)

    # Deduplizierung ueber (platform, external_id)
    merged: dict[tuple[str, str], dict[str, Any]] = {}
    for row in existing_rows + rows:
        key = (str(row.get("platform", "")), str(row.get("external_id", "")))
        merged[key] = row

    buf = io.StringIO()
    writer = csv.DictWriter(buf, fieldnames=CSV_COLUMNS, extrasaction="ignore")
    writer.writeheader()
    for row in merged.values():
        writer.writerow(row)

    with gzip.open(dest_path, "wt", encoding="utf-8", newline="") as gz:
        gz.write(buf.getvalue())

    return dest_path.stat().st_size


def parse_archive_gz(file_path: Path, raw_strings: bool = False) -> list[dict[str, Any]]:
    """Liest eine lokal gecachte archive_YYYY-MM.csv.gz Datei fuer das Dashboard."""
    rows: list[dict[str, Any]] = []
    with gzip.open(file_path, "rt", encoding="utf-8", newline="") as gz:
        reader = csv.DictReader(gz)
        for row in reader:
            if raw_strings:
                rows.append(dict(row))
                continue
            item = dict(row)
            try:
                item["price"] = float(item["price"]) if item.get("price") not in ("", None) else 0.0
            except ValueError:
                item["price"] = 0.0
            try:
                item["previous_price"] = (
                    float(item["previous_price"]) if item.get("previous_price") not in ("", None) else None
                )
            except ValueError:
                item["previous_price"] = None
            try:
                item["deal_score"] = int(float(item["deal_score"])) if item.get("deal_score") else 0
            except ValueError:
                item["deal_score"] = 0
            try:
                item["time_online_minutes"] = (
                    int(float(item["time_online_minutes"]))
                    if item.get("time_online_minutes") not in ("", None)
                    else None
                )
            except ValueError:
                item["time_online_minutes"] = None
            try:
                item["price_history"] = json.loads(item.get("price_history_json") or "[]")
            except json.JSONDecodeError:
                item["price_history"] = []
            rows.append(item)
    return rows


def archive_old_listings(
    after_days: int | None = None,
    dry_run: bool = False,
    allow_local_archive: bool = False,
) -> list[dict[str, Any]]:
    """
    Archiviert removed_or_sold Inserate (aelter als ARCHIVE_AFTER_DAYS, Standard 30 Tage)
    monatsweise als archive_YYYY-MM.csv.gz.
    - Aktualisiert vorher reference_prices, damit kein Median verloren geht.
    - Schreibt Manifest-Eintrag in archive_files.
    - Loescht Zeilen aus der Live-DB erst NACH bestaetigtem Upload (oder bei --allow-local-archive).
    """
    init_db()
    settings = get_settings()
    days = after_days if after_days is not None else settings.archive_after_days
    cutoff = utcnow() - timedelta(days=days)
    summary: list[dict[str, Any]] = []

    with SessionLocal() as db:
        candidates = list(
            db.scalars(
                select(Listing)
                .options(selectinload(Listing.price_history))
                .where(
                    Listing.status == "removed_or_sold",
                    Listing.removed_at.is_not(None),
                    Listing.removed_at <= cutoff,
                )
                .order_by(Listing.removed_at.asc())
            )
        )

        if not candidates:
            logger.info(
                "Keine archivierbaren Inserate gefunden (Status=removed_or_sold, aelter als %d Tage).",
                days,
            )
            return summary

        # Profile laden & reference_prices VOR der Loeschung aktualisieren
        profile_ids = {c.profile_id for c in candidates}
        profiles = {
            p.id: p
            for p in db.scalars(select(SearchProfile).where(SearchProfile.id.in_(profile_ids)))
        }
        for pid in profile_ids:
            refresh_db_medians(db, pid)
        db.commit()

        # Nach Monat (YYYY-MM) gruppieren
        grouped: dict[str, list[Listing]] = defaultdict(list)
        for item in candidates:
            rem = item.removed_at
            assert rem is not None
            rem_utc = rem if rem.tzinfo else rem.replace(tzinfo=timezone.utc)
            period = rem_utc.strftime("%Y-%m")
            grouped[period].append(item)

        cache_dir = settings.archive_cache_dir
        cache_dir.mkdir(parents=True, exist_ok=True)

        for period, items in sorted(grouped.items()):
            filename = f"archive_{period}.csv.gz"
            local_path = cache_dir / filename
            rows = [_serialize_listing_row(it, profiles) for it in items]
            size_bytes = write_monthly_archive_gz(local_path, rows)

            # Pruefen ob echter Google-Drive-Upload moeglich ist
            if not dry_run and _has_gdrive_oauth():
                gdrive_file_id = _upload_to_gdrive(local_path, filename, os.environ["GDRIVE_FOLDER_ID"])
                uploaded = True
                mode = "gdrive"
            elif allow_local_archive and not dry_run:
                gdrive_file_id = f"local:{filename}"
                uploaded = True
                mode = "local_archive"
            else:
                gdrive_file_id = "dry_run_not_uploaded"
                uploaded = False
                mode = "dry_run"

            if uploaded:
                # Manifest in archive_files speichern/aktualisieren
                manifest = db.scalar(select(ArchiveFile).where(ArchiveFile.period == period))
                total_rows = len(parse_archive_gz(local_path, raw_strings=True))
                if manifest:
                    manifest.filename = filename
                    manifest.gdrive_file_id = gdrive_file_id
                    manifest.row_count = total_rows
                    manifest.size_bytes = size_bytes
                    manifest.created_at = utcnow()
                else:
                    db.add(
                        ArchiveFile(
                            period=period,
                            filename=filename,
                            gdrive_file_id=gdrive_file_id,
                            row_count=total_rows,
                            size_bytes=size_bytes,
                            created_at=utcnow(),
                        )
                    )

                # Erst NACH bestaetigtem Upload aus der Live-DB entfernen
                for it in items:
                    db.delete(it)
                db.commit()
                logger.info(
                    "[ARCHIV OK | %s] %s (%d Zeilen, %d Bytes, id=%s) archiviert & aus Live-DB bereinigt.",
                    mode,
                    filename,
                    len(items),
                    size_bytes,
                    gdrive_file_id,
                )
            else:
                logger.info(
                    "[ARCHIV DRY-RUN] %s lokal nach %s geschrieben (%d Zeilen, %d Bytes). "
                    "Keine Google-Drive-Credentials gesetzt -> Live-DB blieb unveraendert.",
                    filename,
                    local_path,
                    len(items),
                    size_bytes,
                )

            summary.append(
                {
                    "period": period,
                    "filename": filename,
                    "row_count": len(items),
                    "size_bytes": size_bytes,
                    "gdrive_file_id": gdrive_file_id,
                    "mode": mode,
                }
            )

    return summary


def load_archive_period(db: Session, period: str) -> tuple[ArchiveFile | None, list[dict[str, Any]], str]:
    """
    On-Demand-Loader fuer das Dashboard:
    - Keine Live-Queries gegen Google Drive.
    - Prueft ./archive_cache/<filename>; falls nicht vorhanden, einmaliger Download ueber gdrive_file_id.
    - Gibt (manifest, geparste_zeilen, quelle_label) zurueck.
    """
    manifest = db.scalar(select(ArchiveFile).where(ArchiveFile.period == period))
    if manifest is None:
        return None, [], "not_found"

    settings = get_settings()
    local_path = settings.archive_cache_dir / manifest.filename

    if local_path.exists():
        return manifest, parse_archive_gz(local_path), "local_cache"

    if manifest.gdrive_file_id.startswith("local:"):
        raise FileNotFoundError(
            f"Lokale Archiv-Datei {local_path} wurde nicht gefunden."
        )

    _download_from_gdrive(manifest.gdrive_file_id, local_path)
    return manifest, parse_archive_gz(local_path), "gdrive_downloaded_to_cache"


def main() -> None:
    configure_logging()
    parser = argparse.ArgumentParser(description="AT-Deal-Radar Monats-Archivierung (Google Drive / Dry-Run)")
    parser.add_argument("--after-days", type=int, default=None, help="Alter in Tagen (Default: ARCHIVE_AFTER_DAYS=30)")
    parser.add_argument("--dry-run", action="store_true", help="Nur lokal exportieren, nicht hochladen/loeschen")
    parser.add_argument(
        "--allow-local-archive",
        action="store_true",
        help="Ohne Google-Drive-Credentials lokal nach archive_cache/ archivieren und Manifest schreiben",
    )
    args = parser.parse_args()
    archive_old_listings(
        after_days=args.after_days,
        dry_run=args.dry_run,
        allow_local_archive=args.allow_local_archive,
    )


if __name__ == "__main__":
    main()
