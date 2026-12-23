from __future__ import annotations

import logging
import os
import time
from datetime import datetime, timezone
from typing import Any

import httpx

from app.adapters.zenmarket_adapter import parse_japan_listing_meta
from app.config import get_settings
from app.models import Listing, SearchProfile
from app.scoring import ScoreResult
from app.wishlist_sniper import WishlistMatch

logger = logging.getLogger(__name__)


def _format_remaining(ends_at: datetime | None) -> str:
    if ends_at is None:
        return "k. A."
    now = datetime.now(timezone.utc)
    end_utc = ends_at if ends_at.tzinfo else ends_at.replace(tzinfo=timezone.utc)
    delta_min = int((end_utc - now).total_seconds() // 60)
    if delta_min <= 0:
        return "Beendet / Gleich vorbei"
    if delta_min < 60:
        return f"in {delta_min} Min"
    hours, mins = divmod(delta_min, 60)
    if hours < 24:
        return f"in {hours}h {mins:02d}m"
    days, rem_h = divmod(hours, 24)
    return f"in {days}T {rem_h}h"


class DiscordNotifier:
    """
    Discord Routing (umgebaut):
    - Kategorie-Channels: normale Deals, Auktionen, Japan
    - Alter Score>=80 Top-Deals-Spam: TOT (abgeschaltet!)
    - DISCORD_WEBHOOK_TOP_DEALS (alter #top-deals Channel) -> Gemini SUPER-HOT Deals
    - DISCORD_WEBHOOK_SUPER_HOT (alter #super-hot Channel) -> EXKLUSIV brutale Wishlist-Sniper-Treffer!
    """

    def __init__(self, timeout_sec: float = 10.0, max_retries: int = 3):
        self.settings = get_settings()
        self.timeout_sec = timeout_sec
        self.max_retries = max_retries

    def resolve_profile_webhook(self, profile: SearchProfile) -> tuple[str | None, str]:
        if profile.discord_webhook_url and profile.discord_webhook_url.strip():
            return profile.discord_webhook_url.strip(), f"db:{profile.category}"

        if profile.discord_webhook_env_key:
            env_val = os.getenv(profile.discord_webhook_env_key)
            if env_val and env_val.strip():
                return env_val.strip(), profile.discord_webhook_env_key

        fallback_key = f"DISCORD_WEBHOOK_{(profile.category or 'sonstiges').upper()}"
        fallback_val = os.getenv(fallback_key)
        if fallback_val and fallback_val.strip():
            return fallback_val.strip(), fallback_key

        return None, profile.discord_webhook_env_key or fallback_key

    def notify_wishlist_hit(
        self,
        profile: SearchProfile,
        listing: Listing,
        match: WishlistMatch,
        *,
        ai_note: str | None = None,
        old_price: float | None = None,
    ) -> str | None:
        """
        Sendet verifizierte BRUTALE Wishlist-Treffer EXKLUSIV in DISCORD_WEBHOOK_SUPER_HOT
        (dein alter #super-hot VIP-Channel -> jetzt deine Sofort-Kaufen Liste!).
        """
        price_val = f"**{listing.price:.2f} €**"
        if old_price is not None and old_price > listing.price:
            price_val = f"~~{old_price:.2f} €~~ → **{listing.price:.2f} €**"

        limit_line = f"≤ {match.limit_eur:.0f} €"
        if match.market_ref:
            limit_line += f"\n(Markt: {match.market_ref})"

        fields = [
            {"name": "💰 Preis", "value": price_val, "inline": True},
            {"name": "🎯 Dein Brutal-Limit", "value": limit_line, "inline": True},
            {"name": "📦 Format / Plattform", "value": f"{match.matched_format}\n{listing.platform.title()} · {listing.location or 'AT'}", "inline": True},
            {"name": "📝 Inserat-Titel", "value": listing.title[:220], "inline": False},
        ]
        if ai_note:
            fields.append({"name": "✅ Gemini Sniper-Check", "value": ai_note[:240], "inline": False})

        embed: dict[str, Any] = {
            "title": f"🎯 SOFORT-KAUFEN TREFFER: {match.item_title[:165]}",
            "url": listing.url,
            "color": 0xEAB308,  # Gold/VIP
            "fields": fields,
            "footer": {"text": f"WISHLIST SNIPER | {match.group} | Quelle: {profile.name}"},
        }
        if listing.description_short:
            embed["description"] = listing.description_short[:260]
        if listing.image_url:
            embed["thumbnail"] = {"url": listing.image_url}

        wishlist_url = self.settings.discord_webhook_super_hot
        return self._dispatch(wishlist_url, "DISCORD_WEBHOOK_SUPER_HOT [WISHLIST-SNIPER]", embed) or "wishlist_alert_sent"

    def notify_japan_deal(
        self,
        profile: SearchProfile,
        listing: Listing,
        score_info: ScoreResult,
        *,
        ai_note: str | None = None,
        translated_title: str | None = None,
        is_super_hot: bool = False,
        super_hot_pitch: str | None = None,
    ) -> str | None:
        meta = parse_japan_listing_meta(listing)
        cost = meta["cost"]
        de_title = translated_title or meta["de_title"]
        display_title = f"{de_title} — {listing.title}" if de_title else listing.title

        color = 0xEA580C if profile.category in ("japan_exclusives", "japan_club_nintendo") else 0x0EA5E9
        prefix = "🇯🇵 JAPAN IMPORT"
        if profile.category == "japan_club_nintendo":
            prefix = "🇯🇵 CLUB NINTENDO"
        elif profile.category == "japan_exclusives":
            prefix = "🇯🇵 JAPAN EXCLUSIVE"

        fields = [
            {
                "name": "Japan-Preis",
                "value": f"**¥{cost.price_jpy:,}**\n(≈ {cost.price_eur:.2f} €)",
                "inline": True,
            },
            {
                "name": "5er-Sammelpaket (AT)",
                "value": f"**≈ {cost.bundle_total_eur:.0f} €**\n(inkl. Fee, Versand & 20% EUSt)",
                "inline": True,
            },
            {
                "name": "Einzeln nach AT",
                "value": f"≈ {cost.single_total_eur:.0f} €\n(ohne IOSS: ~{cost.single_no_ioss_eur:.0f} €)",
                "inline": True,
            },
            {
                "name": "Marktplatz",
                "value": f"{meta['marketplace']} via ZenMarket",
                "inline": True,
            },
            {
                "name": "System & Region",
                "value": f"{meta['system']} · {meta['region']}",
                "inline": True,
            },
            {
                "name": "Score / Status",
                "value": (
                    f"Score **{listing.deal_score}/100**"
                    + (f" · Endet {_format_remaining(listing.ends_at)}" if listing.ends_at else "")
                    + (f" ({listing.bid_count} Gebote)" if listing.bid_count is not None else "")
                ),
                "inline": True,
            },
        ]
        if ai_note:
            fields.append({"name": "KI-Check", "value": ai_note[:220], "inline": False})

        embed: dict[str, Any] = {
            "title": f"{prefix}: {display_title[:175]}",
            "url": listing.url,
            "color": color,
            "fields": fields,
            "footer": {"text": f"Deal-Radar Japan (ZenMarket 500¥ Fix) | {profile.name}"},
        }
        if meta["clean_desc"]:
            embed["description"] = meta["clean_desc"][:240]
        if listing.image_url:
            embed["thumbnail"] = {"url": listing.image_url}

        sent_urls: set[str] = set()
        cat_url, channel_label = self.resolve_profile_webhook(profile)
        msg_id = self._dispatch(cat_url, channel_label, embed)
        if cat_url:
            sent_urls.add(cat_url)

        if is_super_hot:
            self._send_super_hot(
                profile=profile,
                listing=listing,
                score_info=score_info,
                pitch=super_hot_pitch or ai_note,
                sent_urls=sent_urls,
                japan_meta=meta,
                translated_title=de_title,
            )

        return msg_id or "japan_alert_sent"

    def notify_new_deal(
        self,
        profile: SearchProfile,
        listing: Listing,
        score_info: ScoreResult,
        *,
        ai_note: str | None = None,
        is_super_hot: bool = False,
        super_hot_pitch: str | None = None,
    ) -> str | None:
        if listing.deal_score < profile.min_score_for_alert:
            return None

        embed = self._build_deal_embed(
            profile=profile,
            listing=listing,
            score_info=score_info,
            alert_type="NEW_DEAL",
            ai_note=ai_note,
        )
        sent_urls: set[str] = set()
        cat_url, channel_label = self.resolve_profile_webhook(profile)
        message_id = self._dispatch(cat_url, channel_label, embed)
        if cat_url:
            sent_urls.add(cat_url)

        # Alter Score>=80 Top-Deals-Spam ist TOT!
        # Stattdessen routet Gemini SUPER-HOT jetzt auf DISCORD_WEBHOOK_TOP_DEALS!
        if is_super_hot:
            self._send_super_hot(
                profile=profile,
                listing=listing,
                score_info=score_info,
                pitch=super_hot_pitch or ai_note,
                sent_urls=sent_urls,
            )

        return message_id

    def notify_auction_alert(
        self,
        profile: SearchProfile,
        listing: Listing,
        score_info: ScoreResult,
        *,
        is_ending_soon: bool = False,
        ai_note: str | None = None,
        is_super_hot: bool = False,
        super_hot_pitch: str | None = None,
    ) -> str | None:
        eff = listing.effective_price if listing.effective_price is not None else listing.price
        prem = listing.buyer_premium_pct or 0.0
        vat = listing.vat_pct or 0.0
        rem_str = _format_remaining(listing.ends_at)

        prefix = f"⏰ ENDET BALD ({rem_str})" if is_ending_soon else f"🔨 LIQUIDIERUNG (Score {listing.deal_score}/100)"
        color = 0xEF4444 if is_ending_soon else 0x8B5CF6

        fee_note = "0 % Gebühren!" if (prem == 0 and vat == 0) else f"+{prem:.0f}% Aufgeld, +{vat:.0f}% USt."
        fields = [
            {"name": "Aktuelles Gebot", "value": f"{listing.price:.2f} €", "inline": True},
            {"name": "Effektivpreis (real)", "value": f"**≈ {eff:.2f} €**\n({fee_note})", "inline": True},
            {"name": "Restzeit", "value": f"**{rem_str}**", "inline": True},
            {"name": "Auktionshaus", "value": listing.platform.replace("_", " ").title(), "inline": True},
            {"name": "Abholort / Versand", "value": listing.location or "Österreich", "inline": True},
            {"name": "Gebote / Score", "value": f"{listing.bid_count if listing.bid_count is not None else '?'} Gebote · Score {listing.deal_score}", "inline": True},
        ]
        if ai_note:
            fields.append({"name": "KI-Check", "value": ai_note[:200], "inline": False})

        embed: dict[str, Any] = {
            "title": f"{prefix}: {listing.title[:170]}",
            "url": listing.url,
            "color": color,
            "fields": fields,
            "footer": {"text": f"Deal-Radar Liquidierungen | {profile.name}"},
        }
        if listing.description_short:
            embed["description"] = listing.description_short[:240]
        if listing.image_url:
            embed["thumbnail"] = {"url": listing.image_url}

        sent_urls: set[str] = set()
        cat_url, channel_label = self.resolve_profile_webhook(profile)
        msg_id = self._dispatch(cat_url, channel_label, embed)
        if cat_url:
            sent_urls.add(cat_url)

        if is_super_hot:
            self._send_super_hot(
                profile=profile,
                listing=listing,
                score_info=score_info,
                pitch=super_hot_pitch or ai_note,
                sent_urls=sent_urls,
            )

        return msg_id or "auction_alert_sent"

    def _send_super_hot(
        self,
        *,
        profile: SearchProfile,
        listing: Listing,
        score_info: ScoreResult,
        pitch: str | None,
        sent_urls: set[str],
        japan_meta: dict[str, Any] | None = None,
        translated_title: str | None = None,
    ) -> str | None:
        """
        UMGEBAUT: Gemini-kuratierte SUPER-HOT Deals gehen jetzt an DISCORD_WEBHOOK_TOP_DEALS
        (dein alter #top-deals Channel — der alte Score>=80 Top-Deals Spam ist tot!).
        """
        hot_url = self.settings.discord_webhook_top_deals
        if hot_url and hot_url in sent_urls:
            return None

        if japan_meta is not None:
            cost = japan_meta["cost"]
            price_line = f"**≈ {cost.bundle_total_eur:.0f} € im 5er-Paket** (JP: ¥{cost.price_jpy:,} / {cost.price_eur:.0f} €)"
            title_prefix = "🚨 GEMINI SUPER-HOT JAPAN"
            disp_title = translated_title or listing.title
            plat_line = f"{japan_meta['marketplace']} (ZenMarket)"
        elif listing.is_auction:
            eff = listing.effective_price if listing.effective_price is not None else listing.price
            price_line = f"**≈ {eff:.2f} €** (Gebot: {listing.price:.2f} € · Restzeit: {_format_remaining(listing.ends_at)})"
            title_prefix = "🚨 GEMINI SUPER-HOT AUKTION"
            disp_title = listing.title
            plat_line = f"{listing.platform.title()} · {listing.location or 'AT'}"
        else:
            price_line = f"**{listing.price:.2f} {listing.currency}**"
            title_prefix = "🚨 GEMINI SUPER-HOT DEAL"
            disp_title = listing.title
            plat_line = f"{listing.platform.title()} · {listing.location or 'AT'}"

        fields = [
            {"name": "Preis", "value": price_line, "inline": True},
            {"name": "Plattform & Ort", "value": plat_line, "inline": True},
            {"name": "Deal-Score", "value": f"**{listing.deal_score} / 100**", "inline": True},
            {
                "name": "💎 Warum Gemini diesen Deal kuratiert hat",
                "value": (pitch or "Massiv unter Marktwert eingestuft.")[:250],
                "inline": False,
            },
        ]

        embed: dict[str, Any] = {
            "title": f"{title_prefix}: {disp_title[:165]}",
            "url": listing.url,
            "color": 0xDC2626,
            "fields": fields,
            "footer": {"text": f"GEMINI CURATED SUPER-HOT | {profile.name} ({profile.category})"},
        }
        if listing.description_short:
            embed["description"] = listing.description_short[:260]
        if listing.image_url:
            embed["thumbnail"] = {"url": listing.image_url}

        return self._dispatch(hot_url, "DISCORD_WEBHOOK_TOP_DEALS [SUPER-HOT]", embed)

    def notify_price_drop(
        self,
        profile: SearchProfile,
        listing: Listing,
        old_price: float,
        score_info: ScoreResult,
        *,
        ai_note: str | None = None,
    ) -> str | None:
        if old_price <= 0 or listing.price >= old_price:
            return None

        drop_pct = round(((old_price - listing.price) / old_price) * 100.0, 1)
        if drop_pct < self.settings.discord_price_drop_min_pct:
            return None

        embed = self._build_deal_embed(
            profile=profile,
            listing=listing,
            score_info=score_info,
            alert_type="PRICE_DROP",
            old_price=old_price,
            drop_pct=drop_pct,
            ai_note=ai_note,
        )

        drop_url = self.settings.discord_webhook_price_drops
        if drop_url:
            return self._dispatch(drop_url, "DISCORD_WEBHOOK_PRICE_DROPS", embed)

        cat_url, channel_label = self.resolve_profile_webhook(profile)
        return self._dispatch(cat_url, f"PRICE_DROP->{channel_label}", embed)

    def _build_deal_embed(
        self,
        *,
        profile: SearchProfile,
        listing: Listing,
        score_info: ScoreResult,
        alert_type: str,
        old_price: float | None = None,
        drop_pct: float | None = None,
        ai_note: str | None = None,
    ) -> dict[str, Any]:
        if alert_type == "PRICE_DROP":
            color = 0xF59E0B
            prefix = f"📉 PREISSENKUNG (-{drop_pct:.0f}%)"
        elif listing.deal_score >= self.settings.discord_top_deal_score:
            color = 0x10B981
            prefix = f"🔥 TOP-DEAL (Score {listing.deal_score}/100)"
        else:
            color = 0x3B82F6
            prefix = f"✨ NEUER DEAL (Score {listing.deal_score}/100)"

        price_str = f"**{listing.price:.2f} {listing.currency}**"
        if old_price is not None:
            price_str = f"~~{old_price:.2f} €~~ → **{listing.price:.2f} {listing.currency}**"

        ref_str = "n/a"
        if score_info.reference_price is not None:
            sav = f" ({score_info.savings_pct:+.1f}%)" if score_info.savings_pct is not None else ""
            ref_str = f"{score_info.reference_price:.2f} €{sav} [{score_info.reference_source}]"

        fields = [
            {"name": "Preis", "value": price_str, "inline": True},
            {"name": "Vergleichsbasis", "value": ref_str, "inline": True},
            {"name": "Deal-Score", "value": f"**{listing.deal_score} / 100**", "inline": True},
            {"name": "Ort", "value": listing.location or "Unbekannt", "inline": True},
            {"name": "Zustand", "value": listing.condition or "k. A.", "inline": True},
            {
                "name": "Versand",
                "value": "Ja" if listing.shipping_available else "Nur Abholung / k. A.",
                "inline": True,
            },
        ]
        if ai_note:
            fields.append({"name": "KI-Check", "value": ai_note[:200], "inline": False})

        embed: dict[str, Any] = {
            "title": f"{prefix}: {listing.title[:180]}",
            "url": listing.url,
            "color": color,
            "fields": fields,
            "footer": {
                "text": f"Deal-Radar | {profile.name} ({profile.category}) | {listing.platform}"
            },
        }
        if listing.description_short:
            embed["description"] = listing.description_short[:260]
        if listing.image_url:
            embed["thumbnail"] = {"url": listing.image_url}
        return embed

    def _dispatch(self, webhook_url: str | None, channel_label: str, embed: dict[str, Any]) -> str | None:
        if not webhook_url:
            logger.info(
                "[DISCORD DRY-RUN | %s] %s | %s | Link: %s",
                channel_label,
                embed.get("title"),
                " | ".join(f"{f['name']}: {f['value']}" for f in embed.get("fields", [])[:3]),
                embed.get("url"),
            )
            return None

        target_url = f"{webhook_url}{'&' if '?' in webhook_url else '?'}wait=true"
        payload = {"username": "Deal-Radar", "embeds": [embed]}

        for attempt in range(1, self.max_retries + 1):
            try:
                with httpx.Client(timeout=self.timeout_sec) as client:
                    resp = client.post(target_url, json=payload)

                if resp.status_code in (200, 204):
                    if resp.status_code == 200:
                        data = resp.json()
                        return str(data.get("id")) if data.get("id") else None
                    return None

                if resp.status_code == 429:
                    retry_after = self._extract_retry_after(resp)
                    logger.warning(
                        "Discord Rate-Limit (%s) - warte %.2fs (Versuch %d/%d)",
                        channel_label,
                        retry_after,
                        attempt,
                        self.max_retries,
                    )
                    time.sleep(min(retry_after, 10.0))
                    continue

                logger.error(
                    "Discord Webhook Fehler (%s): HTTP %s - %s",
                    channel_label,
                    resp.status_code,
                    resp.text[:200],
                )
                return None

            except httpx.HTTPError as exc:
                logger.error("Discord Netzwerkfehler (%s): %s", channel_label, exc)
                if attempt < self.max_retries:
                    time.sleep(1.5 * attempt)

        return None

    @staticmethod
    def _extract_retry_after(resp: httpx.Response) -> float:
        header_val = resp.headers.get("Retry-After")
        if header_val:
            try:
                return float(header_val)
            except ValueError:
                pass
        try:
            body = resp.json()
            return float(body.get("retry_after", 2.0))
        except Exception:
            return 2.0
