from __future__ import annotations

import logging
import os
from dataclasses import dataclass
from pathlib import Path
from dotenv import load_dotenv

load_dotenv(override=False)


def _normalize_database_url(raw_url: str | None) -> str:
    if not raw_url or not raw_url.strip():
        return "sqlite:///./local_dev.db"
    url = raw_url.strip()
    if url.startswith("postgres://"):
        url = url.replace("postgres://", "postgresql://", 1)
    return url


def _parse_bool(raw: str | None, default: bool = True) -> bool:
    if raw is None:
        return default
    return raw.strip().lower() not in ("0", "false", "no", "off", "")


def _parse_country_set(raw: str | None, default: str = "AT") -> tuple[str, ...]:
    src = raw if (raw and raw.strip()) else default
    return tuple(sorted({c.strip().upper() for c in src.split(",") if c.strip()}))


@dataclass(frozen=True)
class Settings:
    database_url: str
    gemini_api_key: str | None
    gemini_model: str
    ai_gatekeeper_enabled: bool
    vinted_allowed_countries: tuple[str, ...]
    discord_webhook_super_hot: str | None
    discord_webhook_top_deals: str | None
    discord_webhook_price_drops: str | None
    discord_top_deal_score: int
    discord_price_drop_min_pct: float
    auction_alert_minutes_before_end: int
    gdrive_folder_id: str | None
    gdrive_client_id: str | None
    gdrive_client_secret: str | None
    gdrive_refresh_token: str | None
    gdrive_service_account_json: str | None
    archive_after_days: int
    archive_cache_dir: Path
    scan_jitter_ratio: float
    log_level: str

    @property
    def is_sqlite(self) -> bool:
        return self.database_url.startswith("sqlite")

    @property
    def has_ai_gatekeeper(self) -> bool:
        return bool(self.ai_gatekeeper_enabled and self.gemini_api_key)

    @property
    def has_gdrive_oauth(self) -> bool:
        return bool(
            self.gdrive_folder_id
            and self.gdrive_client_id
            and self.gdrive_client_secret
            and self.gdrive_refresh_token
        )

    @property
    def has_gdrive_credentials(self) -> bool:
        return self.has_gdrive_oauth or bool(self.gdrive_folder_id and self.gdrive_service_account_json)


def get_settings() -> Settings:
    return Settings(
        database_url=_normalize_database_url(os.getenv("DATABASE_URL")),
        gemini_api_key=(os.getenv("GEMINI_API_KEY") or "").strip() or None,
        gemini_model=(os.getenv("GEMINI_MODEL") or "gemini-3.5-flash-lite").strip(),
        ai_gatekeeper_enabled=_parse_bool(os.getenv("AI_GATEKEEPER_ENABLED"), default=True),
        vinted_allowed_countries=_parse_country_set(os.getenv("VINTED_ALLOWED_COUNTRIES"), default="AT"),
        discord_webhook_super_hot=(os.getenv("DISCORD_WEBHOOK_SUPER_HOT") or "").strip() or None,
        discord_webhook_top_deals=(os.getenv("DISCORD_WEBHOOK_TOP_DEALS") or "").strip() or None,
        discord_webhook_price_drops=(os.getenv("DISCORD_WEBHOOK_PRICE_DROPS") or "").strip() or None,
        discord_top_deal_score=int(os.getenv("DISCORD_TOP_DEAL_SCORE", "80")),
        discord_price_drop_min_pct=float(os.getenv("DISCORD_PRICE_DROP_MIN_PCT", "10")),
        auction_alert_minutes_before_end=int(os.getenv("AUCTION_ALERT_MINUTES_BEFORE_END", "90")),
        gdrive_folder_id=os.getenv("GDRIVE_FOLDER_ID") or None,
        gdrive_client_id=os.getenv("GDRIVE_CLIENT_ID") or None,
        gdrive_client_secret=os.getenv("GDRIVE_CLIENT_SECRET") or None,
        gdrive_refresh_token=os.getenv("GDRIVE_REFRESH_TOKEN") or None,
        gdrive_service_account_json=os.getenv("GDRIVE_SERVICE_ACCOUNT_JSON") or None,
        archive_after_days=int(os.getenv("ARCHIVE_AFTER_DAYS", "30")),
        archive_cache_dir=Path(os.getenv("ARCHIVE_CACHE_DIR", "./archive_cache")),
        scan_jitter_ratio=float(os.getenv("SCAN_JITTER_RATIO", "0.20")),
        log_level=os.getenv("LOG_LEVEL", "INFO").upper(),
    )


def configure_logging() -> None:
    settings = get_settings()
    logging.basicConfig(
        level=getattr(logging, settings.log_level, logging.INFO),
        format="%(asctime)s | %(levelname)-7s | %(name)s | %(message)s",
    )
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("httpcore").setLevel(logging.WARNING)
