from __future__ import annotations

import logging
from collections.abc import Generator
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from app.config import get_settings

logger = logging.getLogger(__name__)


class Base(DeclarativeBase):
    pass


def _build_engine():
    settings = get_settings()
    connect_args = {"check_same_thread": False} if settings.is_sqlite else {}
    return create_engine(
        settings.database_url,
        connect_args=connect_args,
        pool_pre_ping=True,
        future=True,
    )


engine = _build_engine()
SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False, expire_on_commit=False)


def ensure_schema_migrations() -> None:
    """
    Ergaenzt neue Auktions-Spalten auf bestehenden Neon-PostgreSQL- oder SQLite-Datenbanken,
    ohne bestehende Daten zu verlieren (idempotent).
    """
    settings = get_settings()
    insp = inspect(engine)
    if not insp.has_table("listings"):
        return

    existing_cols = {col["name"] for col in insp.get_columns("listings")}

    if settings.is_sqlite:
        migrations = [
            ("is_auction", "ALTER TABLE listings ADD COLUMN is_auction BOOLEAN NOT NULL DEFAULT 0"),
            ("ends_at", "ALTER TABLE listings ADD COLUMN ends_at DATETIME"),
            ("bid_count", "ALTER TABLE listings ADD COLUMN bid_count INTEGER"),
            ("buyer_premium_pct", "ALTER TABLE listings ADD COLUMN buyer_premium_pct FLOAT"),
            ("vat_pct", "ALTER TABLE listings ADD COLUMN vat_pct FLOAT"),
            ("effective_price", "ALTER TABLE listings ADD COLUMN effective_price FLOAT"),
        ]
    else:
        migrations = [
            ("is_auction", "ALTER TABLE listings ADD COLUMN IF NOT EXISTS is_auction BOOLEAN NOT NULL DEFAULT FALSE"),
            ("ends_at", "ALTER TABLE listings ADD COLUMN IF NOT EXISTS ends_at TIMESTAMPTZ"),
            ("bid_count", "ALTER TABLE listings ADD COLUMN IF NOT EXISTS bid_count INTEGER"),
            ("buyer_premium_pct", "ALTER TABLE listings ADD COLUMN IF NOT EXISTS buyer_premium_pct DOUBLE PRECISION"),
            ("vat_pct", "ALTER TABLE listings ADD COLUMN IF NOT EXISTS vat_pct DOUBLE PRECISION"),
            ("effective_price", "ALTER TABLE listings ADD COLUMN IF NOT EXISTS effective_price DOUBLE PRECISION"),
        ]

    applied = []
    with engine.begin() as conn:
        for col_name, ddl in migrations:
            if col_name not in existing_cols:
                conn.execute(text(ddl))
                applied.append(col_name)
        if applied:
            conn.execute(text("CREATE INDEX IF NOT EXISTS ix_listings_is_auction ON listings (is_auction)"))
            conn.execute(text("CREATE INDEX IF NOT EXISTS ix_listings_ends_at ON listings (ends_at)"))
            logger.info("Schema-Migration ausgefuehrt: Spalten %s zu 'listings' hinzugefuegt.", applied)


def init_db() -> None:
    """Erstellt alle Tabellen und fuehrt fehlende Spalten-Migrationen aus."""
    import app.models  # noqa: F401

    Base.metadata.create_all(bind=engine)
    ensure_schema_migrations()


def get_db() -> Generator[Session, None, None]:
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


if __name__ == "__main__":
    init_db()
    settings = get_settings()
    db_type = "SQLite (lokaler Fallback)" if settings.is_sqlite else "PostgreSQL"
    print(f"[OK] Datenbankschema & Migrationen bereit ({db_type}).")
