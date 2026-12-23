from __future__ import annotations

import json
import logging
import re
from dataclasses import dataclass
from typing import Any, Sequence

import httpx

from app.config import get_settings

logger = logging.getLogger(__name__)

GEMINI_API_BASE = "https://generativelanguage.googleapis.com/v1beta/models"
FALLBACK_MODELS = (
    "gemini-3.5-flash-lite",
    "gemini-3.5-flash",
    "gemini-3.1-flash-lite",
    "gemini-flash-lite-latest",
    "gemini-flash-latest",
)

CATEGORY_RULES: dict[str, str] = {
    "pokemon_tech": (
        "Gesucht: Echte Pokémon Videospiele (GameBoy, GBA, DS, 3DS, Switch), Pokémon Konsolen/Handhelds oder Pokémon Technik. "
        "ABLEHNEN: Sammelkarten/TCG/Booster/PSA/Carte/Lotto/Fan-Art, Kleidung/Anzüge/Schuhe/Kostüme, leere Hüllen/OVP, offensichtliche Fakes/Repros, Tausch/Suche."
    ),
    "pokemon": (
        "Gesucht: Pokémon Spiele, Konsolen oder interessantes Pokémon Spielzeug/Plüsch/Sammlungen. "
        "ABLEHNEN: Sammelkarten/TCG/Booster/PSA/Carte/Lotto/Fan-Art, jegliche Kleidung/Kinderanzüge/Pyjamas/Schuhe/Textilien, leere Verpackungen, Tausch/Suche."
    ),
    "gaming": (
        "Gesucht: Konsolen (PS2, PS3, Xbox Classic/360, GameCube, Wii, Wii U, Switch 1), Handhelds (GB/GBA/DS/3DS/PSP/Vita), "
        "Spiele, Controller & Gaming-Konvolute. "
        "ABLEHNEN: PS1/N64/SNES/NES, defekte/Bastler-Geräte, leere Hüllen/Kartons, reine FIFA/PES-Massenware, Musik-CDs/Vinyl/Schallplatten, Möbel, Tausch/Suche."
    ),
    "homeserver": (
        "Gesucht: Kompakte, stromsparende Office-/Mini-PCs für Home-Server/Proxmox (Dell OptiPlex Micro, Lenovo ThinkCentre Tiny, "
        "HP EliteDesk/ProDesk Mini, Intel NUC, N100 Mini-PC, Fujitsu Esprimo, Synology/QNAP NAS). "
        "ABLEHNEN: Defekte Geräte, einzelne Netzteile/Kabel/Halterungen/Monitore/Tastaturen, Leergehäuse, alte riesige Tower ohne Wert, Handys/Reparatur-Werbung."
    ),
    "tech": (
        "Gesucht: NUR echte PC-Upgrades oberhalb von Intel i9-9900K + RTX 2080 Ti (11GB) + 32GB RAM + 1.6TB SSD! "
        "Also z. B. RTX 4070 Super/4070 Ti/4080/4090/5070/5080, RX 7900 XT/XTX/9070 XT, Ryzen 7800X3D/9800X3D, AM5-Bundles, 2TB/4TB NVMe SSDs. "
        "ABLEHNEN: Jedes Downgrade (z. B. RTX 3060/3070/4060, alte Mainboards, DDR4, 256GB/512GB SSDs), Laptops, Wasserkühler ohne Karte, Schmuck, Münzen, Mikrofone, Handys, Reparatur-Anzeigen."
    ),
    "books": (
        "Gesucht: Gefragte DEUTSCHE oder ENGLISCHE Bücher-Pakete/Sammlungen (Stephen King, Manga-Reihen wie One Piece/Berserk/usw., beliebte Fantasy/Sci-Fi-Autoren wie Sanderson/Tolkien/Dune/Pratchett/Witcher/Warhammer/Cixin Liu). "
        "ABLEHNEN: Französische/Italienische/Spanische Ausgaben, Esoterik, Astrologie, Random-Biografien, Kochbücher, Schulbücher, alte Lexika, einzelne unattraktive Bücher, Hörbücher/CDs/DVDs."
    ),
    "bluray": (
        "Gesucht: Attraktive DEUTSCHE/AT Blu-ray Sammlungen, Konvolute, Boxen, Steelbooks oder 4K UHD Pakete. "
        "ABLEHNEN: Französische/Italienische/Spanische Editionen (VF/ITA), reine DVD-Pakete, leere Hüllen, einzelne Standard-Filme zum Normalpreis, Lockpreise ('ab 1 € pro Stück')."
    ),
    "auctions": (
        "Gesucht: Interessante Liquidierungs-/Insolvenz-/Behörden-Lose (IT, Mini-PCs, Laptops, Gaming, Werkzeug, Restposten-Konvolute) mit echtem Wert oder Flipping-Potenzial bezogen auf den Effektivpreis. "
        "ABLEHNEN: Offensichtlicher Schrott, Defektware, leere Kartons/Paletten, wertloser Kleinmüll."
    ),
    "japan_consoles": (
        "Gesucht (JAPAN IMPORT): NUR funktionierende Nintendo Handhelds VOR der Switch "
        "(3DS, 3DS LL/XL, New 3DS, New 3DS LL/XL, 2DS, New 2DS LL/XL, DS, DS Lite, DSi/LL, GB/GBC/GBA/GBA SP/GameBoy Micro), "
        "Nintendo GameCube Konsolen ODER PS Vita (PCH-1000/2000). "
        "ABLEHNEN: Nintendo Switch, PS1/2/3/4/5, Xbox, Wii/Wii U, Junk/Defekt (ジャンク/動作未確認/通電不可/液晶割れ/ヒンジ割れ), "
        "stark vergilbte Displays (液晶黄ばみ stark), leere Kartons (箱のみ/空箱), Ersatzteile, Akkus, Kabel, Schutzfolien, Hüllen."
    ),
    "japan_games": (
        "Gesucht (JAPAN IMPORT): Interessante japanische Retro-Spiele, Boxed/OVP-Editionen, Sammler-Sets oder Spiele-Konvolute "
        "für 3DS/DS, GBA/GB, GameCube oder PS Vita (z. B. Pokémon JP, Zelda, Fire Emblem, Mother, Kirby, Mario, Persona, Dragon Quest). "
        "ABLEHNEN: Leere Hüllen/Anleitungen ohne Spiel (箱のみ/説明書のみ), Repros/Fakes, wertlose 100-Yen-Massenware (Sport/Pachinko/Gehirnjogging), Switch/PS4/PS5."
    ),
    "japan_tech": (
        "Gesucht (JAPAN IMPORT): Hochwertiges Original-Zubehör für Nintendo Handhelds (vor Switch), GameCube oder PS Vita: "
        "GameCube Original-Controller (Spice Orange, Emerald Blue, WaveBird), Game Boy Player inkl. Start-Disc, "
        "PS Vita Original-Speicherkarten (32GB/64GB) & Docks/Cradles, originale Nintendo-Ladeschalen. "
        "ABLEHNEN: Billige Drittanbieter-Klone (互換品/社外品), generische USB-Kabel, Batterien, Schutzfolien, Silikonhüllen, Defektware."
    ),
    "japan_club_nintendo": (
        "Gesucht (JAPAN IMPORT): Echte, seltene 'Club Nintendo Japan' (クラブニンテンドー) Prämien & Exclusives: "
        "Mario/Luigi/Wario GameCube-Controller, Game & Watch Replicas, 3DS/DS Card Cases, Soundtracks, Figuren, Hanafuda, Taschen, Sonder-Zubehör. "
        "ABLEHNEN: Beschädigter Schrott, leere Verpackungen, normale Nicht-Club-Nintendo-Artikel."
    ),
    "japan_exclusives": (
        "Gesucht (JAPAN IMPORT): Echte Limited Editions, Special Editions & Japan-Exclusives für 3DS/2DS/New 3DS LL, DS/GBA, GameCube & PS Vita "
        "(z. B. Pokémon Center Editionen, Zelda Hylian Shield / Majora's Mask / Hyrule Edition, Fire Emblem, Monster Hunter, Persona, "
        "Spice Orange / Symphonic Green / Hanshin Tigers / Panasonic Q GameCube, Sonderfarben PS Vita). "
        "ABLEHNEN: Normale Standard-Farben ohne Seltenheitswert, Switch/PS4/PS5, Junk/Defekt, leere OVP, Custom-Reshells/Fakes, komplett überteuerte Mondpreise."
    ),
}


@dataclass
class AIDecision:
    keep: bool
    reason: str | None = None
    super_hot: bool = False
    super_hot_pitch: str | None = None
    translated_title: str | None = None


@dataclass
class WishlistVerification:
    confirmed: bool
    note: str | None = None


def _extract_json_payload(raw_text: str) -> Any:
    text = (raw_text or "").strip()
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?\s*", "", text, flags=re.IGNORECASE)
        text = re.sub(r"\s*```$", "", text)
    return json.loads(text)


class AIGatekeeper:
    """
    Zweistufiger KI-Tuersteher, Japan-Uebersetzer, SUPER-HOT Kurator & Wishlist-Sniper-Pruefer.
    """

    def __init__(self, timeout_sec: float = 22.0, max_batch_size: int = 12):
        self.settings = get_settings()
        self.timeout_sec = timeout_sec
        self.max_batch_size = max_batch_size
        self._disabled_for_run = False

    @property
    def is_active(self) -> bool:
        return self.settings.has_ai_gatekeeper and not self._disabled_for_run

    def _post_gemini(self, prompt: str, max_tokens: int = 2048) -> tuple[Any | None, str]:
        payload = {
            "contents": [{"role": "user", "parts": [{"text": prompt}]}],
            "generationConfig": {
                "temperature": 0.1,
                "maxOutputTokens": max_tokens,
                "responseMimeType": "application/json",
            },
        }
        models_to_try: list[str] = [self.settings.gemini_model]
        for fb in FALLBACK_MODELS:
            if fb not in models_to_try:
                models_to_try.append(fb)

        headers = {
            "Content-Type": "application/json",
            "x-goog-api-key": self.settings.gemini_api_key or "",
        }
        resp_json: dict[str, Any] | None = None
        used_model = self.settings.gemini_model

        try:
            with httpx.Client(timeout=self.timeout_sec) as client:
                for model_name in models_to_try:
                    url = f"{GEMINI_API_BASE}/{model_name}:generateContent"
                    resp = client.post(url, headers=headers, json=payload)
                    if resp.status_code == 200:
                        resp_json = resp.json()
                        used_model = model_name
                        break
                    if resp.status_code == 404:
                        continue
                    if resp.status_code == 429:
                        logger.warning("Gemini API Rate-Limit (429) erreicht - KI-Gatekeeper pausiert fuer diesen Lauf.")
                        self._disabled_for_run = True
                        return None, model_name
                    if resp.status_code in (401, 403):
                        logger.error("Gemini API-Key ungueltig/abgelehnt (HTTP %s).", resp.status_code)
                        self._disabled_for_run = True
                        return None, model_name
                    logger.warning("Gemini API HTTP %s (%s).", resp.status_code, model_name)
                    return None, model_name
        except httpx.HTTPError as exc:
            logger.warning("Gemini API Netzwerkfehler (%s).", exc)
            return None, used_model

        if not resp_json:
            return None, used_model

        try:
            parts = resp_json["candidates"][0]["content"]["parts"]
            raw_text = "".join(str(p.get("text") or "") for p in parts)
            parsed = _extract_json_payload(raw_text)
            if isinstance(parsed, dict):
                for v in parsed.values():
                    if isinstance(v, list):
                        parsed = v
                        break
            if isinstance(parsed, list):
                return parsed, used_model
        except Exception as exc:
            logger.warning("Gemini JSON-Parse fehlgeschlagen (%s).", exc)
        return None, used_model

    def verify_wishlist_matches(
        self,
        candidates: Sequence[dict[str, Any]],
    ) -> dict[str, WishlistVerification]:
        """
        EXTREM STRENGER VIP-Check fuer den #sofort-kaufen Wishlist-Sniper (Fail-Closed wenn Gemini aktiv!).
        Verhindert Lockpreise ("1€ VB"), Einzelstaffeln statt Komplettbox, DVDs statt Blu-ray/4K,
        lose Module statt CIB, Repros/Bootlegs und fremdsprachige Importe.
        """
        if not candidates:
            return {}

        if not self.is_active:
            # Ohne API-Key greift der harte lokale Vorfilter allein
            return {
                str(c["id"]): WishlistVerification(confirmed=True, note="Lokaler Sniper-Check (kein Gemini-Key)")
                for c in candidates
            }

        results: dict[str, WishlistVerification] = {
            str(c["id"]): WishlistVerification(confirmed=False, note="Nicht von Gemini bestaetigt")
            for c in candidates
        }

        for start in range(0, len(candidates), self.max_batch_size):
            chunk = list(candidates[start : start + self.max_batch_size])
            compact = [
                {
                    "id": str(c["id"]),
                    "wishlist_target": c["wishlist_title"],
                    "required_criteria": c["criteria"],
                    "brutal_limit_eur": c["limit_eur"],
                    "listing_title": str(c["title"] or "")[:200],
                    "listing_price_eur": c["price"],
                    "listing_desc": str(c.get("description") or "")[:300],
                    "platform": c.get("platform"),
                    "location": c.get("location"),
                }
                for c in chunk
            ]
            prompt = (
                "Du bist der GNADENLOS STRENGE VIP-Wishlist-Sniper fuer ein oesterreichisches Deal-Radar.\n"
                "Jedes bestaetigte Inserat loest einen sofortigen Handy-Alarm aus. Falschalarme sind absolut tabu!\n"
                "Pruefe fuer JEDES Inserat, ob es WIRKLICH das exakte `wishlist_target` gemaess `required_criteria` ist:\n"
                "- ABLEHNEN (`confirmed: false`), wenn:\n"
                "  1) Einzelstaffel statt Komplettbox (z. B. nur Staffel 1 oder 1-3 statt alle Staffeln).\n"
                "  2) Falsches Format (DVD statt Blu-ray/4K; normale Blu-ray statt 4K UHD bei 4K-Only-Filmen; Buch/Manga/Poster/Figur statt Film/Spiel).\n"
                "  3) Falsche Konsole / Remake (z. B. PS4 statt PS3, Switch statt DS, 2012-Remake statt PS2 2005).\n"
                "  4) Loses Modul ohne Huelle/OVP (bei CIB-Spielen), leere Huelle ohne Spiel/Disc, defekt/Bastler/stark zerkratzt.\n"
                "  5) Offensichtlicher Lockpreis / Platzhalter (z. B. '1 €' oder '5 €' bei einer Liste von 20 Spielen/Filmen mit Einzelpreisen).\n"
                "  6) Repro/Fake/Bootleg oder offensichtlich fremdsprachige Ausgabe ohne Deutsch (FR/IT/ES/UK-Import ohne DE-Ton).\n"
                "- BESTAETIGEN (`confirmed: true`) NUR, wenn alles sauber passt und der Preis ein echtes brutales Schnaeppchen ist!\n\n"
                "Antworte AUSSCHLIESSLICH als JSON-Array:\n"
                '[{"id": "<id>", "confirmed": true, "note": "Knappe 1-Zeilen-Einschaetzung (max 16 Woerter)"}]\n\n'
                f"Kandidaten:\n{json.dumps(compact, ensure_ascii=False)}"
            )
            parsed, used_model = self._post_gemini(prompt, max_tokens=1500)
            if not parsed:
                break

            ok_n = 0
            rej_n = 0
            for entry in parsed:
                if not isinstance(entry, dict) or "id" not in entry:
                    continue
                eid = str(entry["id"])
                conf = bool(entry.get("confirmed", False))
                note = str(entry.get("note") or "").strip()[:180] or None
                results[eid] = WishlistVerification(confirmed=conf, note=note)
                if conf:
                    ok_n += 1
                else:
                    rej_n += 1

            logger.info(
                "Wishlist-Sniper Verifier (%s) | geprueft: %d -> BESTAETIGT: %d, abgelehnt: %d",
                used_model,
                len(chunk),
                ok_n,
                rej_n,
            )
            if self._disabled_for_run:
                break

        return results

    def evaluate_batch(
        self,
        *,
        profile_name: str,
        category: str,
        candidates: Sequence[dict[str, Any]],
    ) -> dict[str, AIDecision]:
        if not candidates:
            return {}

        decisions: dict[str, AIDecision] = {}
        for c in candidates:
            cid = str(c["id"])
            if c.get("is_foreign"):
                decisions[cid] = AIDecision(
                    keep=False,
                    reason="Auslands-Vinted ohne aktive KI-Freigabe uebersprungen",
                    super_hot=False,
                    super_hot_pitch=None,
                )
            else:
                decisions[cid] = AIDecision(keep=True, reason=None, super_hot=False, super_hot_pitch=None)

        if not self.is_active:
            return decisions

        for start in range(0, len(candidates), self.max_batch_size):
            chunk = list(candidates[start : start + self.max_batch_size])
            chunk_res = self._call_gemini_batch(profile_name, category, chunk)
            decisions.update(chunk_res)
            if self._disabled_for_run:
                break

        return decisions

    def _build_prompt(self, profile_name: str, category: str, chunk: list[dict[str, Any]]) -> str:
        cat_lower = (category or "").lower()
        cat_rule = CATEGORY_RULES.get(
            cat_lower,
            "Behalte nur wirklich passende, preislich attraktive Angebote ohne offensichtlichen Spam oder Lockpreise.",
        )
        has_foreign = any(bool(c.get("is_foreign")) for c in chunk)
        is_japan = cat_lower.startswith("japan_") or any(bool(c.get("is_japan")) for c in chunk)

        compact_items = []
        for c in chunk:
            item: dict[str, Any] = {
                "id": str(c["id"]),
                "platform": c.get("platform"),
                "title": str(c.get("title") or "")[:200],
                "price_eur": c.get("price"),
                "deal_score": c.get("score"),
                "desc": str(c.get("description") or "")[:260],
            }
            if c.get("effective_price") is not None:
                item["effective_price_eur"] = c.get("effective_price")
            if c.get("is_foreign"):
                item["foreign_vinted"] = True
                item["origin"] = c.get("location") or c.get("country_code") or "Ausland"
            if is_japan and c.get("location"):
                item["jp_source"] = c.get("location")
            compact_items.append(item)

        foreign_block = ""
        if has_foreign:
            foreign_block = (
                "\n=== STRENGE AUSLANDS-VINTED REGEL (`foreign_vinted: true`) ===\n"
                "Der Nutzer wohnt in OESTERREICH und moechte KEINEN Frankreich-/Italien-Spam im Feed!\n"
                "- Setze `keep: false` fuer ALLE normalen, durchschnittlichen oder mittelmaessigen Angebote aus dem Ausland (90-95% ablehnen!).\n"
                "- Setze `keep: false` fuer fremdsprachige Buecher, Manga, Blu-rays oder textlastige Spiele in FR/IT/ES.\n"
                "- Setze `keep: true` NUR bei `super_hot: true` ODER echter Top-Empfehlung deutlich ~35-50%+ unter AT-Marktpreis.\n"
            )

        japan_block = ""
        if is_japan:
            japan_block = (
                "\n=== JAPAN-IMPORT SPEZIALREGELN (ZenMarket -> Oesterreich) ===\n"
                "1) `price_eur` ist der rohe Japan-Preis; `effective_price_eur` ist der ehrliche Endpreis in Oesterreich im 5er-Sammelpaket "
                "(inkl. ZenMarket 500 JPY Fee, Versandanteil, 20% EUSt & EU-Zoll). Bewerte Preis-Leistung und `super_hot` IMMER anhand von `effective_price_eur` vs. EU-Sammlerwert!\n"
                "2) Fallen-Check: Lehne (`keep: false`) sofort ab bei: Junk/ungetestet (ジャンク/動作未確認), defekt/Risse (破損/ヒンジ割れ/液晶割れ), "
                "stark vergilbtem Screen (画面黄ばみ/液晶ヤケ stark), leere OVP (箱のみ/空箱), Fake/Reshell, falsche Konsole (Switch/PS2-5/Xbox/Wii), "
                "oder voellig ueberteuerten Mondpreisen (z. B. 500+ € fuer einen normalen 2DS/3DS).\n"
                "3) Uebersetzung: Fuer JEDES Inserat mit `keep: true` schreibe in `translated_title` eine glasklare, knappe DEUTSCHE Uebersetzung "
                "(max. 90 Zeichen).\n"
                "4) `super_hot: true` bei Japan NUR fuer echte Sammler-Goldstuecke / Limited Editions / Club Nintendo Raritaeten, die selbst inkl. "
                "Import (`effective_price_eur`) noch ~40-50%+ unter dem EU-Marktpreis liegen!\n"
            )

        json_schema = (
            '[{"id": "<id>", "keep": true, "super_hot": false, "translated_title": "Kurzer deutscher Titel oder null", '
            '"reason": "Kurzer 1-Zeiler (max 12 Woerter)", "super_hot_pitch": null}]'
            if is_japan
            else '[{"id": "<id>", "keep": true, "super_hot": false, "reason": "Kurzer 1-Zeiler (max 12 Woerter)", "super_hot_pitch": null}]'
        )

        return (
            "Du bist der strenge Deal-Filter UND Chef-Kurator fuer ein oesterreichisches Schnaeppchen- & Sammler-Radar.\n"
            f"Suchprofil: {profile_name} (Kategorie: {category})\n"
            f"Kategorie-Regeln: {cat_rule}\n\n"
            "=== REGELN FUER `keep` ===\n"
            "Setze `keep: false` bei Tausch-/Suchanzeigen, Lockpreisen ('ab 1 €', 'pro Stück'), leeren Verpackungen/OVP, "
            "Bastler/Defekt, gewerblicher Reparatur-Werbung oder fachfremdem Beifang laut Kategorie-Regeln.\n"
            f"{foreign_block}{japan_block}\n"
            "=== ULTRA-STRENGE REGELN FUER `super_hot` (EXTREM SELTEN!) ===\n"
            "95% bis 99% aller gueltigen Deals muessen `super_hot: false` bekommen!\n"
            "Setze `super_hot: true` NUR wenn gleichzeitig: `keep` ist `true`, KEIN Haken/Defekt/Zweifel, UND der Effektivpreis liegt "
            "MASSIV unter dem realen EU-Marktwert (~45-50%+ Ersparnis oder >45 € sicherer Sammler-/Flipping-Vorteil).\n\n"
            "Antworte AUSSCHLIESSLICH mit einem JSON-Array im exakten Format:\n"
            f"{json_schema}\n"
            "- Bei `super_hot: true` schreibe in `super_hot_pitch` eine knappe Begruendung mit EU-Marktwert vs. Angebotspreis (max 22 Woerter).\n"
            "- Bei `super_hot: false` setze `super_hot_pitch` auf null.\n\n"
            f"Inserate:\n{json.dumps(compact_items, ensure_ascii=False)}"
        )

    def _call_gemini_batch(
        self,
        profile_name: str,
        category: str,
        chunk: list[dict[str, Any]],
    ) -> dict[str, AIDecision]:
        prompt = self._build_prompt(profile_name, category, chunk)
        parsed, used_model = self._post_gemini(prompt, max_tokens=2048)
        if not parsed:
            return {}

        out: dict[str, AIDecision] = {}
        kept_n = 0
        dropped_n = 0
        hot_n = 0
        for entry in parsed:
            if not isinstance(entry, dict) or "id" not in entry:
                continue
            eid = str(entry["id"])
            keep = bool(entry.get("keep", True))
            is_hot = bool(keep and entry.get("super_hot", False))
            reason = str(entry.get("reason") or "").strip()[:140] or None
            pitch = str(entry.get("super_hot_pitch") or "").strip()[:220] or None
            tr_title = str(entry.get("translated_title") or "").strip()[:120] or None
            if not is_hot:
                pitch = None
            out[eid] = AIDecision(
                keep=keep,
                reason=reason,
                super_hot=is_hot,
                super_hot_pitch=pitch,
                translated_title=tr_title,
            )
            if keep:
                kept_n += 1
                if is_hot:
                    hot_n += 1
            else:
                dropped_n += 1

        logger.info(
            "KI-Gatekeeper (%s) | '%s' | geprueft: %d -> behalten: %d, aussortiert: %d, SUPER-HOT: %d",
            used_model,
            profile_name,
            len(chunk),
            kept_n,
            dropped_n,
            hot_n,
        )
        return out
