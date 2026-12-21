from __future__ import annotations

from datetime import datetime, timezone
from sqlalchemy import (
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    JSON,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database import Base


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class SearchProfile(Base):
    __tablename__ = "search_profiles"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(160), nullable=False)
    category: Mapped[str] = mapped_column(String(64), nullable=False, default="sonstiges", index=True)
    platform: Mapped[str] = mapped_column(String(32), nullable=False, default="mock", index=True)
    query_url: Mapped[str | None] = mapped_column(Text, nullable=True)
    keywords: Mapped[str | None] = mapped_column(String(255), nullable=True)
    exclude_keywords: Mapped[list[str]] = mapped_column(JSON, nullable=False, default=list)

    min_price: Mapped[float | None] = mapped_column(Float, nullable=True)
    max_price: Mapped[float | None] = mapped_column(Float, nullable=True)
    target_price: Mapped[float | None] = mapped_column(Float, nullable=True)

    reference_source: Mapped[str] = mapped_column(String(32), nullable=False, default="db_median")
    geizhals_url: Mapped[str | None] = mapped_column(Text, nullable=True)

    scan_interval_min: Mapped[int] = mapped_column(Integer, nullable=False, default=15)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, index=True)
    last_scanned_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    discord_webhook_env_key: Mapped[str | None] = mapped_column(String(120), nullable=True)
    discord_webhook_url: Mapped[str | None] = mapped_column(Text, nullable=True)
    min_score_for_alert: Mapped[int] = mapped_column(Integer, nullable=False, default=70)

    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)

    listings: Mapped[list["Listing"]] = relationship(
        back_populates="profile", cascade="all, delete-orphan"
    )
    reference_prices: Mapped[list["ReferencePrice"]] = relationship(
        back_populates="profile", cascade="all, delete-orphan"
    )
    scan_logs: Mapped[list["ScanLog"]] = relationship(
        back_populates="profile", cascade="all, delete-orphan"
    )


class Listing(Base):
    __tablename__ = "listings"
    __table_args__ = (
        UniqueConstraint("platform", "external_id", name="uq_listings_platform_external_id"),
        Index("ix_listings_profile_status", "profile_id", "status"),
        Index("ix_listings_score_status", "deal_score", "status"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    profile_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("search_profiles.id", ondelete="CASCADE"), nullable=False, index=True
    )
    platform: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    external_id: Mapped[str] = mapped_column(String(128), nullable=False)

    title: Mapped[str] = mapped_column(String(300), nullable=False)
    description_short: Mapped[str | None] = mapped_column(String(1000), nullable=True)
    price: Mapped[float] = mapped_column(Float, nullable=False)
    previous_price: Mapped[float | None] = mapped_column(Float, nullable=True)
    currency: Mapped[str] = mapped_column(String(8), nullable=False, default="EUR")

    location: Mapped[str | None] = mapped_column(String(160), nullable=True)
    condition: Mapped[str | None] = mapped_column(String(80), nullable=True)
    shipping_available: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    url: Mapped[str] = mapped_column(Text, nullable=False)
    image_url: Mapped[str | None] = mapped_column(Text, nullable=True)

    # Auktions- & Liquidierungs-Metadaten (fuer den eigenen Auktionen-Tab & Effektivpreis)
    is_auction: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, index=True)
    ends_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True, index=True)
    bid_count: Mapped[int | None] = mapped_column(Integer, nullable=True)
    buyer_premium_pct: Mapped[float | None] = mapped_column(Float, nullable=True)
    vat_pct: Mapped[float | None] = mapped_column(Float, nullable=True)
    effective_price: Mapped[float | None] = mapped_column(Float, nullable=True)

    deal_score: Mapped[int] = mapped_column(Integer, nullable=False, default=50)
    content_hash: Mapped[str] = mapped_column(String(64), nullable=False)

    status: Mapped[str] = mapped_column(String(32), nullable=False, default="active", index=True)
    missed_scans: Mapped[int] = mapped_column(Integer, nullable=False, default=0)

    first_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    last_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    removed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True, index=True)
    time_online_minutes: Mapped[int | None] = mapped_column(Integer, nullable=True)
    discord_message_id: Mapped[str | None] = mapped_column(String(64), nullable=True)

    profile: Mapped["SearchProfile"] = relationship(back_populates="listings")
    price_history: Mapped[list["PriceHistory"]] = relationship(
        back_populates="listing", cascade="all, delete-orphan", order_by="PriceHistory.recorded_at"
    )


class PriceHistory(Base):
    __tablename__ = "price_history"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    listing_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("listings.id", ondelete="CASCADE"), nullable=False, index=True
    )
    price: Mapped[float] = mapped_column(Float, nullable=False)
    recorded_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)

    listing: Mapped["Listing"] = relationship(back_populates="price_history")


class ReferencePrice(Base):
    __tablename__ = "reference_prices"
    __table_args__ = (
        UniqueConstraint("profile_id", "source", name="uq_reference_prices_profile_source"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    profile_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("search_profiles.id", ondelete="CASCADE"), nullable=False, index=True
    )
    source: Mapped[str] = mapped_column(String(32), nullable=False)
    reference_price: Mapped[float] = mapped_column(Float, nullable=False)
    sample_size: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)

    profile: Mapped["SearchProfile"] = relationship(back_populates="reference_prices")


class ArchiveFile(Base):
    __tablename__ = "archive_files"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    period: Mapped[str] = mapped_column(String(16), nullable=False, unique=True, index=True)
    filename: Mapped[str] = mapped_column(String(128), nullable=False)
    gdrive_file_id: Mapped[str] = mapped_column(String(128), nullable=False)
    row_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    size_bytes: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)


class ScanLog(Base):
    __tablename__ = "scan_logs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    profile_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("search_profiles.id", ondelete="CASCADE"), nullable=False, index=True
    )
    platform: Mapped[str] = mapped_column(String(32), nullable=False)
    status: Mapped[str] = mapped_column(String(24), nullable=False, default="ok")
    found_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    new_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    updated_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    duration_ms: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)

    profile: Mapped["SearchProfile"] = relationship(back_populates="scan_logs")
